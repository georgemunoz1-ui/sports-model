"""Opt-in CBB spread/total research; never grants action authority."""
from datetime import datetime
from math import erf, isfinite, sqrt
import hashlib
import json

SETTLEMENT = "FULL_GAME_INCLUDING_OVERTIME"
MIN_HISTORY = 30

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()

def stamp(value):
    t = datetime.fromisoformat(value)
    if t.utcoffset() is None:
        raise ValueError("timezone required")
    return t

def num(value):
    x = float(value)
    if type(value) not in (int, float) or not isfinite(x):
        raise ValueError("finite number required")
    return x

def validate(row):
    f, r = row["forecast"], row["result"]
    if digest(f) != row["forecast_sha256"] or digest(r) != row["result_sha256"]:
        raise ValueError("digest mismatch")
    if f["event_id"] != r["event_id"]:
        raise ValueError("event mismatch")
    if f["league"] != "CBB" or f["settlement"] != SETTLEMENT:
        raise ValueError("wrong cohort")
    if f["identity_verified"] is not True or f["tip_verified"] is not True:
        raise ValueError("reconciliation hold")
    cutoff = stamp(f["frozen_at"])
    start = stamp(f["start_at"])
    if not stamp(f["feature_at"]) <= cutoff < start < stamp(r["observed_at"]):
        raise ValueError("invalid chronology")
    if not f["event_id"] or not f["model_id"]:
        raise ValueError("missing identity")
    for axis in ("margin", "total"):
        num(f[axis])
        if num(f[axis + "_sd"]) <= 0:
            raise ValueError("invalid dispersion")
    if r.get("status") != "FINAL" or r.get("settlement") != SETTLEMENT:
        raise ValueError("result not final full game")
    for side in ("home_score", "away_score"):
        if type(r[side]) is not int or r[side] < 0:
            raise ValueError("invalid score")
    if r["home_score"] == r["away_score"]:
        raise ValueError("full-game tie")
    return f, r

def fit(rows, cutoff, model_id, target_id):
    values = {"margin": [], "total": []}
    seen = set()
    for row in rows:
        f, r = validate(row)
        if f["event_id"] in seen or f["event_id"] == target_id:
            raise ValueError("duplicate or target in training")
        seen.add(f["event_id"])
        if f["model_id"] != model_id or stamp(r["observed_at"]) >= stamp(cutoff):
            raise ValueError("ineligible training row")
        home, away = r["home_score"], r["away_score"]
        for axis, y in (("margin", home - away), ("total", home + away)):
            values[axis].append((y - num(f[axis])) / num(f[axis + "_sd"]))
    n = len(values["margin"])
    if n < MIN_HISTORY:
        return None
    params = {"n": n}
    for axis, z in values.items():
        bias = sum(z) / n
        scale = sqrt(sum((v - bias) ** 2 for v in z) / (n - 1))
        if not isfinite(bias) or not isfinite(scale) or scale <= 0:
            return None
        params[axis] = (bias, scale)
    return params

def implied(price):
    x = num(price)
    if abs(x) < 100:
        raise ValueError("invalid American odds")
    return -x / (100 - x) if x < 0 else 100 / (100 + x)

def normal_win(mu, sd, threshold):
    return 0.5 * (1 + erf((mu - threshold) / (sd * sqrt(2))))

def view(f, expected_hash, expected_id, action_status, reasons):
    out = {"forecast_status": "UNAVAILABLE", "upstream_action_status": action_status,
           "action_authority": False, "reasons": reasons}
    out["action_status"] = "NO_PICK"
    if f is None:
        return out
    if f.get("identity_verified") is not True or f.get("tip_verified") is not True:
        out["forecast_status"] = "RECONCILIATION_HOLD"
        return out
    if not expected_id or f["event_id"] != expected_id or digest(f) != expected_hash:
        raise ValueError("forecast identity or digest")
    if f["league"] != "CBB" or f["settlement"] != SETTLEMENT:
        raise ValueError("wrong cohort")
    if not stamp(f["feature_at"]) <= stamp(f["frozen_at"]) < stamp(f["start_at"]):
        raise ValueError("invalid chronology")
    if not f["model_id"]:
        raise ValueError("missing model ID")
    for axis in ("margin", "total"):
        num(f[axis])
        if num(f[axis + "_sd"]) <= 0:
            raise ValueError("invalid dispersion")
    out.update({"forecast_status": "AVAILABLE", "event_id": f["event_id"],
                "model_id": f["model_id"], "frozen_at": f["frozen_at"],
                "feature_at": f["feature_at"], "start_at": f["start_at"],
                "margin_home_minus_away": f["margin"],
                "margin_sd": f["margin_sd"], "total": f["total"],
                "total_sd": f["total_sd"], "action_status": "NO_PICK",
                "distribution": "NORMAL_APPROXIMATION", "pit": "SELF_ATTESTED"})
    return out

def compare(f, forecast_hash, q, quote_hash, params=None):
    v = view(f, forecast_hash, q["event_id"], "NO_PICK", [])
    if v["forecast_status"] != "AVAILABLE":
        return {"quote_status": "HELD", "action_authority": False}
    if digest(q) != quote_hash or q["settlement"] != SETTLEMENT or not q["book"]:
        raise ValueError("quote digest or contract")
    if not stamp(q["quoted_at"]) <= stamp(q["captured_at"]) < stamp(f["start_at"]):
        raise ValueError("quote chronology")
    axis, line = q["axis"], num(q["line"])
    if axis not in ("margin", "total") or line * 2 != round(line * 2):
        raise ValueError("unsupported market or line")
    threshold = -line if axis == "margin" else line
    mu, sd = num(f[axis]), num(f[axis + "_sd"])
    if params is not None:
        bias, scale = params[axis]
        if not isfinite(bias) or not isfinite(scale) or scale <= 0:
            raise ValueError("invalid calibration")
        mu, sd = mu + bias * sd, sd * scale
    half = 0.5 if threshold == round(threshold) else 0.0
    first = normal_win(mu, sd, threshold + half)
    second = 1 - normal_win(mu, sd, threshold - half)
    push = max(0.0, 1 - first - second)
    if axis == "margin" and threshold == 0:
        decisive = first + second
        if decisive <= 0:
            raise ValueError("degenerate pickem")
        first, second, push = first / decisive, second / decisive, 0.0
    a, b = implied(q["first_price"]), implied(q["second_price"])
    ev1, ev2 = first * (1 / a - 1) - second, second * (1 / b - 1) - first
    sides = ("HOME", "AWAY") if axis == "margin" else ("OVER", "UNDER")
    lean = sides[0] if ev1 >= ev2 else sides[1]
    return {"event_id": f["event_id"], "axis": axis, "line": line,
            "book": q["book"], "captured_at": q["captured_at"],
            "quoted_at": q["quoted_at"], "first_side": sides[0],
            "p_first": first, "p_second": second, "p_push": push,
            "no_vig_first_decisive": a / (a + b),
            "ev_first": ev1, "ev_second": ev2, "research_lean": lean,
            "max_ev": max(ev1, ev2), "quote_status": "SELF_ATTESTED_PRETIP",
            "freshness": "NOT_ASSESSED", "distribution": "NORMAL_APPROXIMATION",
            "action_status": "NO_PICK", "action_authority": False}

def brier(comp, outcome):
    if outcome is None:
        return None
    decisive = comp["p_first"] + comp["p_second"]
    if decisive <= 0:
        return None
    return (comp["p_first"] / decisive - outcome) ** 2

def walk(rows, window=200):
    rows = list(rows)
    if type(window) is not int or window < MIN_HISTORY:
        raise ValueError("invalid window")
    seen = set()
    for row in rows:
        f, r = validate(row)
        if f["event_id"] in seen:
            raise ValueError("duplicate event")
        seen.add(f["event_id"])
    out = []
    for row in sorted(rows, key=lambda x: stamp(x["forecast"]["frozen_at"])):
        f, r = validate(row)
        history = [x for x in rows if x["forecast"]["model_id"] == f["model_id"]
                   and stamp(x["result"]["observed_at"]) < stamp(f["frozen_at"])]
        history.sort(key=lambda x: stamp(x["result"]["observed_at"]))
        history = history[-window:]
        params = fit(history, f["frozen_at"], f["model_id"], f["event_id"])
        for entry in row.get("quotes", []):
            q = entry["quote"]
            base = compare(f, row["forecast_sha256"], q, entry["quote_sha256"])
            trial = compare(f, row["forecast_sha256"], q, entry["quote_sha256"], params) if params else None
            home, away = r["home_score"], r["away_score"]
            actual = home - away if q["axis"] == "margin" else home + away
            threshold = -q["line"] if q["axis"] == "margin" else q["line"]
            y = None if actual == threshold else int(actual > threshold)
            market_score = None if y is None else (base["no_vig_first_decisive"] - y) ** 2
            out.append({"forecast_sha256": row["forecast_sha256"],
                        "quote_sha256": entry["quote_sha256"], "train_n": len(history),
                        "train_ids": [x["forecast"]["event_id"] for x in history],
                        "params": params, "outcome": y, "baseline": base,
                        "candidate": trial, "baseline_brier": brier(base, y),
                        "candidate_brier": brier(trial, y) if trial else None,
                        "market_brier": market_score})
    return {"evaluations": out, "events": len(rows), "pit": "SELF_ATTESTED",
            "action_authority": False}
