"""Chronological, market-blind residual study against retained point and winner forecasts."""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
from hashlib import sha256
from statistics import fmean

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit, logsumexp, softmax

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
    # A doubleheader needs two distinguishable, original starts and a strict boundary.
    team_starts = [(g[side], start) for start, _, g in ordered for side in ("home", "away")]
    if len(set(team_starts)) != len(team_starts):
        raise ValueError("ambiguous team order at the same start")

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


def _fit(training, arm, heads, three_way):
    x = np.array([r["vector"][arm] for r in training], dtype=float)
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-10] = 1.0
    x = (x - center) / scale
    penalty = RIDGE * np.eye(x.shape[1])
    margin = np.array([r["home_score"] - r["away_score"] for r in training])
    total = np.array([r["home_score"] + r["away_score"] for r in training])
    weights = {}
    for key, target in (("margin", margin), ("total", total)):
        if key not in heads:
            continue
        residual = target - np.array([r["base_" + key] for r in training])
        weights[key] = np.linalg.solve(x.T @ x + penalty, x.T @ residual)
    if "p" in heads:
        if three_way:
            # Multinomial offset on (home, draw, away); away is the reference.
            prior = np.array([[r["base_p"], r["base_draw_p"], 1-r["base_p"]-r["base_draw_p"]]
                              for r in training])
            labels = np.where(margin > 0, 0, np.where(margin == 0, 1, 2))
            offset = np.log(prior)
            classes = np.eye(3)[labels]

            def objective(flat):
                w = flat.reshape(x.shape[1], 2)
                z = offset.copy()
                z[:, :2] += x @ w
                loss = np.sum(logsumexp(z, axis=1) - z[np.arange(len(z)), labels]) + RIDGE/2 * (flat @ flat)
                grad = x.T @ (softmax(z, axis=1) - classes)[:, :2] + RIDGE*w
                return loss, grad.ravel()

            fit = minimize(objective, np.zeros(2*x.shape[1]), method="L-BFGS-B", jac=True)
            weights["three_way"] = fit.x.reshape(x.shape[1], 2)
        else:
            decisive = margin != 0
            xw = x[decisive]
            offset = logit([r["base_p"] for r, mask in zip(training, decisive) if mask])
            yw = (margin[decisive] > 0).astype(float)

            def objective(w):
                z = offset + xw @ w
                loss = np.sum(np.logaddexp(0, z) - yw*z) + RIDGE/2 * (w @ w)
                return loss, xw.T @ (expit(z) - yw) + RIDGE*w

            fit = minimize(objective, np.zeros(x.shape[1]), method="L-BFGS-B", jac=True, options={"maxiter": 300})
            weights["p"] = fit.x
        if not fit.success:
            raise ValueError(f"winner fit failed: {fit.message}")
    return {"center": center.tolist(), "scale": scale.tolist(),
            "weights": {k: v.tolist() for k, v in weights.items()}}


def _predict(base, vector, fitted):
    z = (np.array(vector) - fitted["center"]) / fitted["scale"]
    result = dict(base)
    for key, w in fitted["weights"].items():
        change = z @ w
        if key == "three_way":
            prior = np.log([base["p"], base["draw_p"], 1-base["p"]-base["draw_p"]])
            prior[:2] += change
            result["p"], result["draw_p"], result["away_p"] = map(float, softmax(prior))
        elif key == "p":
            result["p"] = float(expit(logit(base["p"]) + change))
        else:
            result[key] = float(base[key] + change)
    return result


def evaluate(games, season, heads=HEADS, *, window=None, three_way=False, profiles_by_id=None):
    # Quotes are never forwarded to feature construction, eligibility, fitting or inference.
    keys = ("event_id", "season", "date", "home", "away", "home_score", "away_score",
            "home_rate", "away_rate", "base_p", "base_margin", "base_total")
    clean = [{**{k: g[k] for k in keys}, **{k: g[k] for k in ("start_utc", "history_before_utc") if k in g}}
             for g in games]
    if three_way and "p" in heads:
        for clean_row, source in zip(clean, games):
            clean_row["base_draw_p"] = source.get("base_draw_p")
    def in_fold(g):
        return window[0] <= g["date"] <= window[1] if window else g["season"] == season
    targets = [g["date"] for g in clean if in_fold(g)]
    if not targets:
        raise ValueError(f"missing evaluation season {season}")
    first, last = min(targets), max(targets)
    train, test, held = [], [], []
    scope = sorted((r for r in clean if r["date"] <= last), key=lambda r: (r["date"], r["event_id"]))
    profile_rows = (as_of_profiles(scope) if profiles_by_id is None else
                    ((g, profiles_by_id[g["event_id"]]) for g in scope))
    for g, profiles in profile_rows:
        is_target = in_fold(g)
        if not is_target and g["date"] >= first:
            continue
        reasons = []
        if profiles is None:
            reasons.append("incomplete_adjusted_15_game_history")
        values = [g.get("base_" + k) for k in heads]
        if three_way and "p" in heads:
            values.append(g.get("base_draw_p"))
        if any(v is None for v in values):
            reasons.append("missing_paired_control")
        elif (not all(np.isfinite(v) for v in values) or ("p" in heads and
              (not 0 < g["base_p"] < 1 or (three_way and not 0 < g["base_draw_p"] < 1 - g["base_p"])))):
            reasons.append("invalid_paired_control")
        if reasons:
            held.append({"event_id": g["event_id"], "date": g["date"], "phase": "evaluation" if is_target
                         else "training", "reasons": reasons})
            continue
        rec = dict(g, vector=_features(*profiles))
        if is_target:
            rec["profiles"] = {"home": profiles[0], "away": profiles[1]}
        (test if is_target else train).append(rec)
    reason = None
    if not train or not test:
        reason = "no chronological paired training rows" if not train else "no paired evaluation rows"
    elif "p" in heads and not three_way and not any(r["home_score"] != r["away_score"] for r in train):
        reason = "no decisive training games"
    states = {} if reason else {arm: _fit(train, arm, heads, three_way) for arm in ARMS[1:]}
    scored = []
    for row in test:
        if reason:
            held.append({"event_id": row["event_id"], "date": row["date"], "phase": "evaluation", "reasons": [reason]})
            continue
        vector = row.pop("vector")
        row["baseline_inputs"] = {k: row["base_" + k] for k in heads}
        if three_way and "p" in heads:
            row["baseline_inputs"]["draw_p"] = row["base_draw_p"]
            row["baseline_inputs"]["away_p"] = 1 - row["base_p"] - row["base_draw_p"]
        base = row["baseline_inputs"]
        row["preds"] = {"baseline": base, **{arm: _predict(base, vector[arm], state)
                                              for arm, state in states.items()}}
        row["feature_vector"] = vector
        scored.append(row)
    # Attach archived comparison fields only after all model predictions are fixed.
    markets = {g["event_id"]: {k: v for k, v in g.items()
                               if k.endswith(("_odds", "_odds_decimal", "_ml_decimal")) or k in ("home_ml", "away_ml", "draw_ml", "home_spread", "recorded_home_spread", "total_line", "closing_prices")}
               for g in games}
    for row in scored:
        row.update(markets[row["event_id"]])
    info = {"status": "BLOCKED" if reason else "EVALUATED", "reason": reason, "heads": list(heads),
            "training_events": len(train), "training_last_date": max((r["date"] for r in train), default=None),
            "training_seasons": sorted({r["season"] for r in train}),
            "training_event_id_sha256": sha256("\n".join(r["event_id"] for r in train).encode()).hexdigest(),
            "evaluation_first_date": first, "evaluation_last_date": last, "evaluation_events": len(targets),
            "evaluation_held": sum(r["phase"] == "evaluation" for r in held),
            "paired_events": len(scored), "ridge": RIDGE, "states": states}
    return scored, held, info
