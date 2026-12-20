"""Historical screening only. No write to active fit, registry or selections.

The selected QB head is reconstructed chronologically. Its full-game results
can never establish a regulation volatility. Ties count for signed residuals
and are excluded only from the conditional binary score. WNBA has no retained
event-level clock or period in the residual vector.
"""
import argparse
import csv
import hashlib
import io
import json
import math
from collections import Counter
from pathlib import Path
from statistics import mean, stdev

ROOT = Path(__file__).resolve().parents[2]
OOF = "data/nfl/qb_margin_v1/fit_02/qb_oof_predictions.csv"
SCORES = "data/research/cross_sport/sources/nflverse_reg_2023_2025.csv"
MEASURE = "data/wnba/model/wnba_margin_sd_measurement.json"
VECTOR = "data/wnba/model/wnba_margin_residuals_2026-08-29.npy"
# OOF and SCORES are also pinned by pipelines/cards/nfl_historical_benchmark.py.
PINS = {
    OOF: "9f1fdd0e7f0fbec6ac2ed6e0f70150e299ef753bdf352f5f46c89bda13ef8b4d",
    SCORES: "fa0dd06dee3d1397b33bc5986827a47658e54d1775a12165e44ca5b2e926400d",
    MEASURE: "97fcabc5d2153d3e388e5fcad790b11251b9b7970415e6b08f469b2c06897ccd",
    VECTOR: "ae9720d42ee28dc7e6cb22a3dd41e9d27d728371c1937cd552cf71a1c3e164e6",
}
COUNTS = {2019: 256, 2020: 256, 2021: 272, 2022: 271, 2023: 272, 2024: 272, 2025: 272}
TRACKS = ("NFL", "CFB-FBS", "CFB-FCS", "CBB", "NBA", "WNBA", "NHL", "MLB", "MLS")


def _verified(path):
    data = (ROOT / path).read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[path]:
        raise ValueError("INPUT_HASH_MISMATCH " + path)
    return data


def _csv(path):
    return csv.DictReader(io.StringIO(_verified(path).decode("utf-8")))


def nfl_rows():
    """Return only validated selected-QB data, ordered by season/week/game ID.

    No odds fields leave the score-source boundary. The QB OOF archive and
    score extract are retained research, not an as-of availability guarantee.
    """
    finals = {}
    for r in _csv(SCORES):
        if r["market"] != "moneyline":
            continue
        game = r["game_id"]
        if (game in finals or r["game_type"] != "REG" or
                game != f"{r['season']}_{int(r['week']):02d}_{r['away_team']}_{r['home_team']}"):
            raise ValueError("SCHEDULE_IDENTITY")
        h, a = int(r["home_score"]), int(r["away_score"])
        finals[game] = h-a, h+a
    rows, seen = [], set()
    for r in _csv(OOF):
        game = r["game_id"]
        year, week = int(r["season"]), int(r["week"])
        if (r["arm"] != "qb" or game in seen or not game.startswith(f"{year}_{week:02d}_")):
            raise ValueError("OOF_IDENTITY")
        seen.add(game)
        nums = {k: float(r[k]) for k in (
            "home_margin", "total_points", "pred_margin", "pred_total", "p_home")}
        m, t = nums["home_margin"], nums["total_points"]
        if (not all(map(math.isfinite, nums.values())) or not 0 < nums["p_home"] < 1
                or not m.is_integer() or not t.is_integer() or t < abs(m) or (t+m) % 2
                or (r["home_win"] != "" if not m else float(r["home_win"]) != int(m > 0))):
            raise ValueError("OOF_SCORE")
        if year >= 2023 and (m, t) != finals.get(game):
            raise ValueError("OOF_FINAL_MISMATCH")
        rows.append(dict(nums, game_id=game, arm="qb", season=year, week=week))
    if (Counter(r["season"] for r in rows) != COUNTS or
            set(finals) != {r["game_id"] for r in rows if r["season"] >= 2023}):
        raise ValueError("INCOMPLETE_COHORT")
    return sorted(rows, key=lambda r: (r["season"], r["week"], r["game_id"]))


def _summary(values):
    if not values or not all(math.isfinite(x) for x in values):
        raise ValueError("INVALID_RESIDUALS")
    return dict(n=len(values), bias=mean(values), sd=stdev(values) if len(values)>1 else None,
                mae=mean(map(abs, values)))


def _metrics(rows):
    margins = [r["home_margin"]-r["pred_margin"] for r in rows]
    totals = [r["total_points"]-r["pred_total"] for r in rows]
    briers = [(r["p_home"]-int(r["home_margin"]>0))**2 for r in rows if r["home_margin"]]
    return dict(n_games=len(rows), n_decided=len(briers), n_ties=len(rows)-len(briers),
                brier=mean(briers) if briers else None, brier_no_skill=0.25,
                margin=_summary(margins), total=_summary(totals))


def _nfl():
    rows = nfl_rows()
    early = [r for r in rows if r["season"] < 2023]
    later = [r for r in rows if r["season"] >= 2023]
    return dict(_metrics(rows), period="FULL_GAME_OT_REGULAR", n_score_crosschecked=len(later),
                model_id="nfl.integrated_context.qb.v1.research",
                information_set="RECONSTRUCTED_QB_OOF_PRIOR_SEASON_FITS",
                seasons_2019_2022=_metrics(early), seasons_2023_2025=_metrics(later),
                status="HOLD", reasons=["OT_INCLUDED", "REUSED_HISTORY", "PIT_UNPROVEN"],
                source_sha256={k:PINS[k] for k in (OOF, SCORES)})


def _wnba():
    import numpy as np
    record = json.loads(_verified(MEASURE))
    values = np.load(io.BytesIO(_verified(VECTOR)), allow_pickle=False)
    if values.shape != (record["n"],) or record["residuals_file"] != VECTOR:
        raise ValueError("VECTOR_IDENTITY")
    # The saved WNBA vector is forecast minus actual. Normalize to actual minus forecast.
    stats = _summary([-float(x) for x in values])
    if (round(stats["sd"], 4) != record["sd_measured"]
            or round(-stats["bias"], 4) != record["mean_residual_home_bias"]):
        raise ValueError("VECTOR_RECEIPT")
    return dict(period="UNVERIFIED", n_games=None, n_residuals=len(values), margin=stats,
                status="HOLD", reasons=["NO_EVENT_IDS", "OT_SCOPE_UNKNOWN"],
                source_sha256={k:PINS[k] for k in (MEASURE, VECTOR)})


def report():
    tracks = {k:dict(status="HOLD", n_games=None, reasons=["NO_BOUND_REGULATION_COHORT"])
              for k in TRACKS}
    for name, reader in (("NFL", _nfl), ("WNBA", _wnba)):
        try:
            tracks[name] = reader()
        except (ValueError, OSError, KeyError, ImportError, EOFError) as exc:
            tracks[name] = dict(status="HOLD", n_games=None, reasons=["SOURCE_ERROR", str(exc)])
    return dict(schema="accuracy.empirical.v2", status="RED/HOLD", action_authority=False,
                official_units=0, pick="NO_PICK", market_overlay=False, active_fit_changed=False,
                residual="actual_minus_forecast", margin="home_minus_away", sd_ddof=1,
                regulation_eligible=[], tracks=tracks)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    dest = parser.parse_args(argv).output
    data = report()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False)+"\n", encoding="utf-8")
    if any("SOURCE_ERROR" in r["reasons"] for r in data["tracks"].values()):
        raise SystemExit("Historical input verification failed. See retained holds.")


if __name__ == "__main__":
    main()
