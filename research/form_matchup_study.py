"""Chronological, market-blind residual study against retained point and winner forecasts."""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
from hashlib import sha256
from statistics import fmean

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit

WINDOWS = (5, 10, 15)
ARMS = ("baseline", "form", "defense", "combined")
HEADS = ("p", "margin", "total")
# Fixed before evaluation. Inputs standardized on the earlier seasons only.
RIDGE = 32.0


def _profile(history):
    if len(history) < 15:
        return None
    recent = list(reversed(history))
    if any(obs["attack"] is None or obs["allowed"] is None for obs in recent):
        return None
    bands = []
    windows = {}
    for end in WINDOWS:
        block = recent[end - 5:end]
        bands.append({k: fmean(row[k] for row in block) for k in ("attack", "allowed")})
        windows[end] = {k: fmean(row[k] for row in recent[:end])
                        for k in ("scored", "conceded", "attack", "allowed")}
    return {"windows": windows, "bands": bands, "event_ids": [r["event_id"] for r in recent],
            "seasons": dict(Counter(r["season"] for r in recent))}


def _features(home, away):
    form, defense, interaction = [], [], []
    for h, a in zip(home["bands"], away["bands"]):
        form.extend((h["attack"], a["attack"]))
        defense.extend((a["allowed"], h["allowed"]))
        interaction.extend((h["attack"] * a["allowed"], a["attack"] * h["allowed"]))
    return {"form": form, "defense": defense, "combined": form + defense + interaction}


def as_of_profiles(games):
    """Honor each archived UTC embargo or, for date-only inputs, freeze the slate. A historical game's adjusted rates use only
    its opponent's preceding 5–15 recorded regular-season games (all windows cross seasons).
    A missing rate invalidates its own window; it never causes an older game to move up.
    """
    history, starts = defaultdict(list), defaultdict(list)
    ordered = []
    for g in games:
        if "start_utc" in g:
            start = datetime.fromisoformat(g["start_utc"])
            boundary = datetime.fromisoformat(g["history_before_utc"])
            if start.utcoffset() is None or boundary.utcoffset() is None or boundary >= start:
                raise ValueError("invalid native UTC history embargo")
        else:
            # Date-only protocol excludes every game on the current slate.
            start = boundary = datetime.combine(date.fromisoformat(g["date"]), time(), timezone.utc)
        ordered.append((start, boundary, g))
    if len({g["event_id"] for _, _, g in ordered}) != len(ordered):
        raise ValueError("duplicate event ID")
    team_days = [(g[side], g["date"]) for _, _, g in ordered for side in ("home", "away")]
    if len(set(team_days)) != len(team_days):
        raise ValueError("ambiguous team order on the same slate")

    def eligible(team, cutoff):
        end = bisect_left(starts[team], cutoff)
        return history[team][max(0, end - 15):end]

    for start, boundary, g in sorted(ordered, key=lambda item: (item[0], item[2]["event_id"])):
        h, a = eligible(g["home"], boundary), eligible(g["away"], boundary)
        hp, ap = _profile(h), _profile(a)
        yield g, ((hp, ap) if hp is not None and ap is not None else None)
        for team, opponent, scored, conceded in (
            (g["home"], a, g["home_rate"], g["away_rate"]),
            (g["away"], h, g["away_rate"], g["home_rate"])
        ):
            record = dict(event_id=g["event_id"], season=g["season"], scored=scored,
                          conceded=conceded, attack=None, allowed=None)
            if len(opponent) >= 5:
                for key, value, opposite_key in (("attack", scored, "conceded"),
                                                   ("allowed", conceded, "scored")):
                    values = [r[opposite_key] for r in opponent]
                    if value is not None and None not in values:
                        record[key] = value - fmean(values)
            starts[team].append(start)
            history[team].append(record)


def _fit(training, arm):
    x = np.array([r["vector"][arm] for r in training], dtype=float)
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-10] = 1.0
    x = (x - center) / scale
    penalty = RIDGE * np.eye(x.shape[1])
    margin = np.array([r["home_score"] - r["away_score"] for r in training])
    total = np.array([r["home_score"] + r["away_score"] for r in training])
    weights = {}
    for key, target in (("margin", margin), ("total", total)):
        residual = target - np.array([r["base_" + key] for r in training])
        weights[key] = np.linalg.solve(x.T @ x + penalty, x.T @ residual)
    decisive = margin != 0
    if not decisive.any():
        raise ValueError("no earlier decisive winner labels")
    xw = x[decisive]
    offset = logit([r["base_p"] for r, mask in zip(training, decisive) if mask])
    yw, w = (margin[decisive] > 0).astype(float), np.zeros(x.shape[1])
    # Convex penalized likelihood with a fixed coefficient of one on the control logit.

    def objective(weights):
        z = offset + xw @ weights
        loss = np.sum(np.logaddexp(0, z) - yw*z) + RIDGE/2 * (weights @ weights)
        gradient = xw.T @ (expit(z) - yw) + RIDGE*weights
        return loss, gradient

    fit = minimize(objective, w, method="L-BFGS-B", jac=True, options={"maxiter": 300})
    if not fit.success:
        raise ValueError(f"winner fit failed: {fit.message}")
    weights["p"] = fit.x
    return {"center": center.tolist(), "scale": scale.tolist(),
            "weights": {k: v.tolist() for k, v in weights.items()}}


def _predict(base, vector, fitted):
    z = (np.array(vector) - fitted["center"]) / fitted["scale"]
    changes = {key: float(z @ w) for key, w in fitted["weights"].items()}
    return {"p": float(expit(logit(base["p"]) + changes["p"])),
            "margin": base["margin"] + changes["margin"], "total": base["total"] + changes["total"]}


def evaluate(games, season):
    # Quotes are never forwarded to feature construction, eligibility, fitting or inference.
    keys = ("event_id", "season", "date", "home", "away", "home_score", "away_score",
            "home_rate", "away_rate", "base_p", "base_margin", "base_total")
    clean = [{**{k: g[k] for k in keys}, **{k: g[k] for k in ("start_utc", "history_before_utc") if k in g}}
             for g in games]
    targets = [g["date"] for g in clean if g["season"] == season]
    if not targets:
        raise ValueError(f"missing evaluation season {season}")
    first, last = min(targets), max(targets)
    train, test, held = [], [], []
    for g, profiles in as_of_profiles([r for r in clean if r["date"] <= last]):
        is_target = g["season"] == season
        if not is_target and g["date"] >= first:
            continue
        reasons = []
        if profiles is None:
            reasons.append("incomplete_adjusted_15_game_history")
        if any(g["base_" + k] is None for k in HEADS):
            reasons.append("missing_paired_control")
        elif not (0 < g["base_p"] < 1 and all(np.isfinite(g["base_" + k]) for k in HEADS)):
            reasons.append("invalid_paired_control")
        if reasons:
            held.append({"event_id": g["event_id"], "date": g["date"], "phase": "evaluation" if is_target
                         else "training", "reasons": reasons})
            continue
        rec = dict(g, vector=_features(*profiles))
        if is_target:
            rec["profiles"] = {"home": profiles[0], "away": profiles[1]}
        (test if is_target else train).append(rec)
    if not train or not test:
        raise ValueError(f"no paired training or evaluation records in {season}: {len(train)}/{len(test)}")
    states = {arm: _fit(train, arm) for arm in ARMS[1:]}
    scored = []
    for row in test:
        vector = row.pop("vector")
        row["baseline_inputs"] = {k: row["base_" + k] for k in HEADS}
        base = row["baseline_inputs"]
        row["preds"] = {"baseline": base, **{arm: _predict(base, vector[arm], state)
                                              for arm, state in states.items()}}
        row["feature_vector"] = vector
        scored.append(row)
    # Attach archived comparison fields only after all model predictions are fixed.
    markets = {g["event_id"]: {k: v for k, v in g.items()
                               if k.endswith(("_odds", "_odds_decimal", "_ml_decimal")) or k in ("home_ml", "away_ml", "home_spread", "total_line")}
               for g in games}
    for row in scored:
        row.update(markets[row["event_id"]])
    info = {"training_events": len(train), "training_last_date": max(r["date"] for r in train),
            "training_seasons": sorted({r["season"] for r in train}),
            "training_event_id_sha256": sha256("\n".join(r["event_id"] for r in train).encode()).hexdigest(),
            "evaluation_first_date": first, "evaluation_last_date": last, "evaluation_events": len(targets),
            "evaluation_held": sum(r["phase"] == "evaluation" for r in held),
            "paired_events": len(scored), "ridge": RIDGE, "states": states}
    return scored, held, info
