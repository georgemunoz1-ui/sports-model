"""Research CBB joint forecast: margin, total, winner, and seeded draws.

RESEARCH_ONLY. Not a selected default and not registered in selection.py.
Injury points, home-court points, and market lines are caller inputs; this
module never fetches or invents them.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime

MODEL = "cbb.pace_margin.joint.v1.research"
SETTLEMENT = "FULL_GAME_INCLUDING_OVERTIME"
MIN_SIMS = 50_000
MIN_HISTORY = 30
MAX_ABS_ADJUSTMENT = 15.0


def _finite(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"FINITE_REQUIRED:{name}") from exc
    if not math.isfinite(number):
        raise ValueError(f"FINITE_REQUIRED:{name}")
    return number


def _positive(value, name):
    number = _finite(value, name)
    if number <= 0:
        raise ValueError(f"POSITIVE_REQUIRED:{name}")
    return number


def _adjustment(value, name):
    number = _finite(value, name)
    if abs(number) > MAX_ABS_ADJUSTMENT:
        raise ValueError(f"ADJUSTMENT_RANGE:{name}")
    return number


def _stamp(value, name):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"TIMESTAMP_REQUIRED:{name}") from exc
    if moment.tzinfo is None:
        raise ValueError(f"TIMEZONE_REQUIRED:{name}")
    return moment


def _sha(value, name):
    text = str(value)
    if len(text) != 64 or any(c not in "0123456789abcdef" for c in text):
        raise ValueError(f"SHA256_REQUIRED:{name}")
    return text


def digest(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def center(record):
    """Possession identity shared with cbb.pace_scoring.empirical.v1.research."""
    pace = _positive(record["projected_possessions"], "projected_possessions")
    average = _positive(record["division_average"], "division_average")
    home = (
        _positive(record["home_offense"], "home_offense")
        * _positive(record["away_defense"], "away_defense")
        / (average * 100)
    )
    away = (
        _positive(record["away_offense"], "away_offense")
        * _positive(record["home_defense"], "home_defense")
        / (average * 100)
    )
    return pace, home, away


def _injury_points(record):
    raw = record.get("injury_points")
    if raw is None:
        return 0.0, 0.0, "NOT_SUPPLIED"
    if not isinstance(raw, dict):
        raise ValueError("INJURY_POINTS_OBJECT_REQUIRED")
    home = _adjustment(raw.get("home", 0.0), "injury_points.home")
    away = _adjustment(raw.get("away", 0.0), "injury_points.away")
    return home, away, "SUPPLIED_POINTS"


def expected_score(record):
    pace, home_ppp, away_ppp = center(record)
    if record.get("neutral_site"):
        home_court, court_status = 0.0, "NEUTRAL"
    else:
        if "home_court_points" not in record:
            raise ValueError("HOME_COURT_POINTS_REQUIRED")
        home_court = _adjustment(record["home_court_points"], "home_court_points")
        court_status = "SUPPLIED"
    home_injury, away_injury, injury_status = _injury_points(record)
    home = pace * home_ppp + home_court + home_injury
    away = pace * away_ppp + away_injury
    if home <= 0 or away <= 0:
        raise ValueError("NONPOSITIVE_PROJECTED_SCORE")
    return {
        "projected_possessions": pace,
        "home_points_per_possession": home_ppp,
        "away_points_per_possession": away_ppp,
        "home_court_points": home_court,
        "home_court_status": court_status,
        "injury_status": injury_status,
        "home_injury_points": home_injury,
        "away_injury_points": away_injury,
        "projected_home_points": home,
        "projected_away_points": away,
        "projected_margin": home - away,
        "projected_total": home + away,
    }


def _history_residuals(record):
    history = record.get("history")
    if not history:
        return None
    if digest(history) != record.get("history_sha256"):
        raise ValueError("CBB_HISTORY_BINDING")
    cutoff = _stamp(record["cutoff"], "cutoff")
    start = _stamp(record["start"], "start")
    if not cutoff < start:
        raise ValueError("CBB_CUTOFF_NOT_BEFORE_START")
    margins, totals, seen = [], [], {record["event_id"]}
    for old in history:
        key = old["event_id"]
        if key in seen or old.get("league") != "cbb" or old.get("settlement") != SETTLEMENT:
            raise ValueError("CBB_HISTORY_IDENTITY")
        seen.add(key)
        if not (
            _stamp(old["forecast_frozen"], "forecast_frozen")
            < _stamp(old["start"], "start")
            <= _stamp(old["final_observed"], "final_observed")
            <= cutoff
        ):
            raise ValueError("CBB_HISTORY_CLOCK")
        _sha(old["forecast_sha256"], "forecast_sha256")
        _sha(old["final_sha256"], "final_sha256")
        margin, total = old.get("final_margin"), old.get("final_total")
        if type(margin) is not int or type(total) is not int or total <= 0:
            raise ValueError("CBB_HISTORY_SCORE")
        past = expected_score(old)
        margins.append(margin - past["projected_margin"])
        totals.append(total - past["projected_total"])
    return margins, totals


def _sd(values, supplied, name):
    if supplied is not None:
        return _positive(supplied, name), "SUPPLIED"
    if not values or len(values) < MIN_HISTORY:
        raise ValueError(f"SD_REQUIRED:{name}")
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    if var <= 0:
        raise ValueError(f"SD_REQUIRED:{name}")
    return math.sqrt(var), "HISTORY_RESIDUAL"


def simulate(record, *, simulations=100_000):
    """Seeded joint-normal draws. Cover and over rates are comparisons, not picks."""
    import numpy as np

    if simulations < MIN_SIMS:
        raise ValueError("simulation_count_below_50000")
    expected = expected_score(record)
    residuals = _history_residuals(record)
    margin_sd, margin_sd_status = _sd(
        None if residuals is None else residuals[0], record.get("margin_sd"), "margin_sd"
    )
    total_sd, total_sd_status = _sd(
        None if residuals is None else residuals[1], record.get("total_sd"), "total_sd"
    )
    rho_status = "SUPPLIED" if "rho" in record else "DEFAULT_ZERO_ASSUMPTION"
    rho = _finite(record.get("rho", 0.0), "rho")
    if not -0.95 <= rho <= 0.95:
        raise ValueError("RHO_RANGE")
    snapshot = {
        "model_id": MODEL,
        "expected": expected,
        "margin_sd": margin_sd,
        "total_sd": total_sd,
        "rho": rho,
        "simulations": simulations,
    }
    feature_hash = digest(snapshot)
    material = f"{record['event_id']}:{record['card_date']}:{MODEL}:{feature_hash}".encode()
    seed = int.from_bytes(hashlib.sha256(material).digest()[:8], "big")
    rng = np.random.Generator(np.random.PCG64(seed))
    z = rng.multivariate_normal([0.0, 0.0], [[1.0, rho], [rho, 1.0]], size=simulations)
    margin = expected["projected_margin"] + margin_sd * z[:, 0]
    total = expected["projected_total"] + total_sd * z[:, 1]
    home = (total + margin) / 2
    away = (total - margin) / 2
    home_win_p = float(np.mean(margin > 0))
    away_win_p = float(np.mean(margin < 0))
    market = record.get("market") or {}
    out = {
        "model_id": MODEL,
        "learning_status": "RESEARCH_ONLY",
        "action_authority": False,
        "official_release": False,
        "settlement": SETTLEMENT,
        "event_id": record["event_id"],
        "simulation_count": simulations,
        "random_seed": seed,
        "feature_snapshot_hash": feature_hash,
        "margin_sd": margin_sd,
        "margin_sd_status": margin_sd_status,
        "total_sd": total_sd,
        "total_sd_status": total_sd_status,
        "rho": rho,
        "rho_status": rho_status,
        "projected_home_points": expected["projected_home_points"],
        "projected_away_points": expected["projected_away_points"],
        "projected_margin": expected["projected_margin"],
        "projected_total": expected["projected_total"],
        "home_win_p": home_win_p,
        "away_win_p": away_win_p,
        "simulated_winner": "home" if home_win_p > away_win_p else "away" if away_win_p > home_win_p else "tie",
        "negative_score_draw_p": float(np.mean((home <= 0) | (away <= 0))),
        "home_points_mean": float(np.mean(home)),
        "away_points_mean": float(np.mean(away)),
        "inputs": {
            "home_court_status": expected["home_court_status"],
            "injury_status": expected["injury_status"],
            "market_status": "SUPPLIED" if market else "NOT_SUPPLIED",
        },
    }
    if "home_spread" in market:
        spread = _finite(market["home_spread"], "home_spread")
        out["reference_home_spread"] = spread
        out["home_cover_p"] = float(np.mean(margin + spread > 0))
        out["away_cover_p"] = float(np.mean(margin + spread < 0))
    if "total" in market:
        line = _finite(market["total"], "total")
        out["reference_total"] = line
        out["over_p"] = float(np.mean(total > line))
        out["under_p"] = float(np.mean(total < line))
    out["output_hash"] = digest({k: v for k, v in out.items() if k != "output_hash"})
    return out
