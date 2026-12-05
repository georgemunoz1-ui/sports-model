"""Aggregate the fixed December 5–18 CBB holdout from frozen-panel daily grade reports."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from scipy.special import expit, logit
from scipy.stats import t

from models.common.discrete_research import finite, source_hash
from scripts.ats_holdout_diagnostics import bootstrap_interval, confidence_bins, slope_profile

STUDY = Path(__file__).resolve().parents[1] / "data/research/closing_holdout_20261205"
FILES = {
    "protocol": "protocol.json",
    "ats_model": "frozen_ats_calibrator.json",
    "total_model": "cbb_total_location_fit.json",
}
COUNTS = (
    "scheduled",
    "eligible",
    "verified_finals",
    "spread_close",
    "total_close",
    "spread_graded",
    "total_graded",
    "spread_decisive",
    "total_decisive",
)
ARMS = ("raw", "challenger", "neutral", "market_benchmark")


def paired(values, days):
    return {
        "mean": float(np.mean(values)) if len(values) else None,
        "slate_bootstrap_95": bootstrap_interval(values, days),
    }


def probability(value):
    value = finite(value)
    if not 0 <= value <= 1:
        raise ValueError("INVALID_PROBABILITY")
    return value


def validate_day(day, pins, window):
    if (
        day.get("schema") != "sports.cbb_frozen_closing_day.v1"
        or day.get("action_authority") is not False
        or day.get("date") not in window
        or day.get("status") not in {"AWAITING_FINALS", "PARTIAL_FINALS", "FINALIZED"}
    ):
        raise ValueError("INVALID_DAY_OR_WINDOW")
    if any(day["input_sha256"].get(k) != v for k, v in pins.items()):
        raise ValueError("PROTOCOL_OR_MODEL_HASH_MISMATCH")
    for name in ("panel", "close_board", "close_capture"):
        source_hash(day["input_sha256"][name])
    c = day["counts"]
    if any(type(c[k]) is not int or c[k] < 0 for k in COUNTS):
        raise ValueError("BAD_COVERAGE_COUNT")
    if not c["verified_finals"] <= c["eligible"] <= c["scheduled"]:
        raise ValueError("BAD_COVERAGE_DENOMINATOR")
    if (
        (day["status"] == "AWAITING_FINALS" and c["verified_finals"] > 0)
        or (day["status"] == "FINALIZED" and c["verified_finals"] != c["eligible"])
        or (day["status"] == "PARTIAL_FINALS" and not 0 < c["verified_finals"] < c["eligible"])
    ):
        raise ValueError("DAILY_FINAL_STATUS_DISAGREES")
    if c["verified_finals"]:
        source_hash(day["input_sha256"]["finals"])
    totals = {r["event_id"]: r for r in day["totals"]}
    contracts = {(r["event_id"], r["market"]): r for r in day["contracts"]}
    if (
        len(totals) != len(day["totals"])
        or len(contracts) != len(day["contracts"])
        or len(totals) != c["verified_finals"]
    ):
        raise ValueError("DUPLICATE_OR_MISMATCHED_GRADE")
    for (eid, market), r in contracts.items():
        if (
            eid not in totals
            or market not in {"spread", "total"}
            or r["n_books"] < 2
            or r["side"] != {"spread": "home", "total": "over"}[market]
            or r["outcome"] not in {"win", "push", "loss"}
        ):
            raise ValueError("INVALID_MATCHED_CONTRACT")
    for market in ("spread", "total"):
        rows = [r for (_, m), r in contracts.items() if m == market]
        if (
            len(rows) != c[market + "_graded"]
            or len(rows) > c[market + "_close"]
            or c[market + "_close"] > c["eligible"]
            or sum(r["outcome"] != "push" for r in rows) != c[market + "_decisive"]
        ):
            raise ValueError("CLOSE_DENOMINATOR_MISMATCH")
    for eid, row in totals.items():
        if row.get("matched_close") is not ((eid, "total") in contracts):
            raise ValueError("TOTAL_MATCH_FLAG_DISAGREES")
    return set(totals)


def clustered_slope(p, y, days, fit):
    """Slate-cluster sandwich with finite-cluster correction for the logistic slope."""
    slope = fit["slope"]
    groups = sorted(set(days))
    if slope is None or len(groups) < 2 or len(y) <= 2:
        return None
    design = np.column_stack([np.ones_like(p), logit(p)])
    fitted = expit(design @ np.array([fit["intercept"], slope]))
    info = design.T @ ((fitted * (1 - fitted))[:, None] * design)
    if np.linalg.matrix_rank(info) != 2:
        return None
    per_game = design * (y - fitted)[:, None]
    scores = np.vstack([per_game[days == day].sum(axis=0) for day in groups])
    bread = np.linalg.inv(info)
    variance = (bread @ (scores.T @ scores) @ bread)[1, 1]
    g, n = len(groups), len(p)
    se = np.sqrt(max(0.0, variance) * g / (g - 1) * (n - 1) / (n - 2))
    half = t.ppf(0.975, g - 1) * se
    return [float(slope - half), float(slope + half)]


def closing_contract_summary(dated_contracts, market):
    side = {"spread": "home", "total": "over"}[market]
    outcomes = Counter(r["outcome"] for _, r in dated_contracts)
    paired_contracts = [
        (day, r) for day, r in dated_contracts
        if r["outcome"] != "push" and all(r[arm]["p_decisive"] is not None for arm in ARMS)
    ]
    rows = [r for _, r in paired_contracts]
    days = np.array([d for d, _ in paired_contracts])
    y = np.array([int(r["outcome"] == "win") for r in rows])
    scores = {}
    probs = {}
    for arm in ARMS:
        p = probs[arm] = np.array([probability(r[arm]["p_decisive"]) for r in rows])
        if arm == "neutral" and np.any(p != 0.5):
            raise ValueError("INVALID_NEUTRAL_PROBABILITY")
        mass = np.where(y == 1, p, 1 - p)
        with np.errstate(divide="ignore"):
            scores[arm] = {"brier": (p - y) ** 2, "log_loss": -np.log(mass)}
    arms = {}
    differences = {}
    for arm in ARMS:
        arms[arm] = {
            key: float(np.mean(vals)) if len(vals) and np.all(np.isfinite(vals)) else None
            for key, vals in scores[arm].items()
        }
        if arm == "challenger":
            continue
        differences[arm] = {}
        for metric, values in scores["challenger"].items():
            other = scores[arm][metric]
            if np.all(np.isfinite(values)) and np.all(np.isfinite(other)):
                differences[arm][metric] = paired(values - other, days)
            else:
                differences[arm][metric] = dict(
                    mean=None, slate_bootstrap_95=None, reason="ZERO_OBSERVED_PROBABILITY"
                )
    decisive = outcomes["win"] + outcomes["loss"]
    result = dict(
        market=market,
        side=side,
        side_outcomes={key: outcomes[key] for key in ("win", "push", "loss")},
        n=len(y),
        n_matched_contracts=len(dated_contracts),
        n_matched_decisive_contracts=decisive,
        n_undefined_conditional=decisive - len(y),
        slates=len(set(days)),
        scores=arms,
        challenger_minus=differences,
    )
    if market == "total":
        return result

    calibration = {}
    for arm in ("raw", "challenger"):
        p = probs[arm]
        fit = slope_profile(p, y)
        fit["slope_slate_clustered_95"] = clustered_slope(p, y, days, fit)
        bins, ties = confidence_bins(p, y)
        confidence = np.maximum(p, 1 - p)
        bucket = np.minimum(9, np.floor(confidence * 10 + 1e-12).astype(int))
        direction = ~np.isclose(p, 0.5, atol=1e-12, rtol=0)
        errors = confidence - ((p > 0.5) == y)
        for b in bins:
            ix = direction & (bucket == round(10 * b["lower"]))
            gap = paired(errors[ix], days[ix])
            b["overconfidence"] = gap
            b["slates"] = len(set(days[ix]))
            b["assessed_within_10pp"] = (
                gap["slate_bootstrap_95"][1] <= 0.1
                if b["games"] >= 10 and gap["slate_bootstrap_95"] is not None
                else None
            )
        # Preferred-side folding merges p and 1-p. Keep the signed home-probability
        # bins as well, including the outcomes assigned low home-cover probabilities.
        home_bins = []
        home_bucket = np.minimum(9, np.floor(p * 10 + 1e-12).astype(int))
        for i in range(10):
            ix = home_bucket == i
            home_bins.append(
                dict(
                    lower=i / 10,
                    upper=(i + 1) / 10,
                    games=int(ix.sum()),
                    home_wins=int(y[ix].sum()),
                    mean_home_probability=float(np.mean(p[ix])) if np.any(ix) else None,
                    observed_home_rate=float(np.mean(y[ix])) if np.any(ix) else None,
                    probability_minus_observed=paired((p - y)[ix], days[ix]),
                )
            )
        calibration[arm] = {
            "fit": fit,
            "preferred_side_bins": bins,
            "direction_ties": ties,
            "signed_home_probability_bins": home_bins,
        }
    high_bins = calibration["challenger"]["preferred_side_bins"][1:]
    assessed = [b for b in high_bins if b["assessed_within_10pp"] is not None]
    result.update(
        calibration=calibration,
        assessed_high_bins=len(assessed),
        high_bin_status="NO_ASSESSED_HIGH_CONFIDENCE_BINS" if not assessed else "SEE_INDIVIDUAL_BINS",
    )
    return result


def totals_summary(dated_rows):
    days = [day for day, _ in dated_rows]
    rows = [r for _, r in dated_rows]
    arms = {}
    for arm in ("raw", "challenger"):
        items = [r[arm] for r in rows]
        summary = {
            k: float(np.mean([finite(e[k]) for e in items])) if items else None
            for k in ("crps", "bias", "absolute_error")
        }
        pit = np.zeros(10)
        edges = np.linspace(0.0, 1.0, 11)
        for e in items:
            lo, hi = probability(e["pit_lower"]), probability(e["pit_upper"])
            if hi < lo:
                raise ValueError("INVERTED_DISCRETE_PIT")
            if hi == lo:
                pit[min(np.searchsorted(edges, lo, side="right") - 1, 9)] += 1
            else:
                pit += np.maximum(0, np.minimum(hi, edges[1:]) - np.maximum(lo, edges[:-1])) / (hi - lo)
        summary["pit_decile_fraction"] = (pit / len(items)).tolist() if items else None
        summary["central_intervals"] = {}
        for label in ("50", "80", "90"):
            intervals = [e["central_intervals"][label] for e in items]
            hits = sum(i["hit"] for i in intervals)
            summary["central_intervals"][label] = {
                "hits": hits,
                "n": len(rows),
                "coverage": hits / len(rows) if rows else None,
                "mean_width": float(np.mean([i["width"] for i in intervals])) if intervals else None,
            }
        arms[arm] = summary
    delta = [r["challenger"]["crps"] - r["raw"]["crps"] for r in rows]
    return dict(
        n=len(rows), slates=len(set(days)), arms=arms, challenger_minus_raw_crps=paired(delta, days)
    )


def summarize(reports, *, now=None):
    pins = {k: hashlib.sha256((STUDY / path).read_bytes()).hexdigest() for k, path in FILES.items()}
    protocol = json.loads((STUDY / FILES["protocol"]).read_text())
    if pins["protocol"] != "f52d6b8deb7e1051ce6434a3d39400644e30709a4c5454e277414c3fb7dc0361":
        raise ValueError("SCORER_REQUIRES_FROZEN_PROTOCOL_V1")
    first, last = (date.fromisoformat(protocol[k]) for k in ("first_slate", "last_slate"))
    window = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    date_status, counts, seen = {}, Counter(), set()
    contracts = {"spread": [], "total": []}
    totals = []
    for report in sorted(reports, key=lambda d: d["date"]):
        observed = validate_day(report, pins, window)
        day = report["date"]
        if day in date_status or observed & seen:
            raise ValueError("DUPLICATE_SLATE_OR_EVENT")
        seen.update(observed)
        date_status[day] = report["status"]
        counts.update({k: report["counts"][k] for k in COUNTS})
        totals.extend((day, row) for row in report["totals"])
        for row in report["contracts"]:
            contracts[row["market"]].append((day, row))
    ats_result = closing_contract_summary(contracts["spread"], "spread")
    total_result = totals_summary(totals)
    matched_total = totals_summary([(day, r) for day, r in totals if r["matched_close"]])
    pacific = ZoneInfo(protocol["timezone"])
    clock = now or datetime.now(pacific)
    if clock.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    missing = [d for d in window if d not in date_status]
    complete = (
        clock.astimezone(pacific).date() > last
        and not missing
        and all(s == "FINALIZED" for s in date_status.values())
    )

    def upper_below(diff, threshold):
        if not complete:
            return None
        interval = diff["slate_bootstrap_95"]
        return interval[1] < threshold if interval is not None else None

    deltas = ats_result["challenger_minus"]
    fit = ats_result["calibration"]["challenger"]["fit"]
    high_bins = ats_result["calibration"]["challenger"]["preferred_side_bins"][1:]
    populated = [b["assessed_within_10pp"] for b in high_bins if b["games"]]
    # A claim about the populated range needs an assessment in each populated bin.
    # Empty higher bins stay explicitly outside this claim, without erasing low bins.
    tested_high = None
    if complete and populated:
        if False in populated:
            tested_high = False
        elif None not in populated:
            tested_high = True
    screen = {
        "complete_window": complete,
        "ats_50_decisive_multiple_slates": ats_result["n"] >= 50 and ats_result["slates"] >= 2,
        "ats_brier_vs_neutral_upper_below_minus_0_005": upper_below(deltas["neutral"]["brier"], -0.005),
        "ats_log_loss_vs_neutral_upper_below_zero": upper_below(deltas["neutral"]["log_loss"], 0),
        "ats_brier_vs_market_upper_below_zero": upper_below(deltas["market_benchmark"]["brier"], 0),
        "ats_log_loss_vs_market_upper_below_zero": upper_below(deltas["market_benchmark"]["log_loss"], 0),
        "ats_calibration_slope_0_8_to_1_2": (
            0.8 <= fit["slope"] <= 1.2 if complete and fit["slope"] is not None else None
        ),
        "totals_crps_all_upper_below_zero": upper_below(total_result["challenger_minus_raw_crps"], 0),
    }
    screen["ats_eligible_high_confidence_bins_within_10pp"] = tested_high
    ats_gates = {k: v for k, v in screen.items() if k.startswith("ats_")}
    if not complete:
        assessment = "WINDOW_INCOMPLETE"
    elif not ats_gates["ats_50_decisive_multiple_slates"]:
        assessment = "INSUFFICIENT_DECISIVE_GAMES_OR_SLATES"
    elif tested_high is None or any(v is None for v in ats_gates.values()):
        assessment = "INCOMPLETE_CALIBRATION_OR_EFFECT_EVIDENCE"
    elif not all(ats_gates.values()):
        assessment = "RESEARCH_SCREEN_NOT_MET"
    else:
        assessment = "RESEARCH_SCREEN_MET_FOR_ASSESSED_RANGE"
    return {
        "schema": "sports.cbb_fixed_window_summary.v1",
        "protocol_sha256": pins["protocol"],
        "slate_status": date_status,
        "missing_slates": missing,
        "window_complete": complete,
        "counts": {k: counts[k] for k in COUNTS},
        "screen_timing": "WINDOW_COMPLETE" if complete else "AWAITING_COMPLETE_WINDOW",
        "status": "FIXED_WINDOW_DESCRIPTIVE" if not complete else "FIXED_WINDOW_RESEARCH_REVIEW",
        "uncertainty": "Event-weighted paired differences from 10,000 whole-Pacific-slate bootstrap draws. Few slates give imprecise limits. Bin hit-rate exact intervals assume independent games.",
        "ats": ats_result,
        "closing_total_contracts": closing_contract_summary(contracts["total"], "total"),
        "totals_all_verified": total_result,
        "totals_at_matched_total_close": matched_total,
        "screen": screen,
        "ats_screen_assessment": {
            "status": assessment,
            "failed": [k for k, v in ats_gates.items() if v is False],
            "unassessed": [k for k, v in ats_gates.items() if v is None],
            "high_bins_without_evidence": [b["lower"] for b in high_bins if b["games"] == 0],
            "high_bins_with_insufficient_precision": [
                b["lower"] for b in high_bins if b["games"] and b["assessed_within_10pp"] is None
            ],
            "scope": "Only populated and assessed bins support a bin-level conclusion.",
        },
        "decision": "HOLD",
        "action_authority": False,
        "changes_defaults": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="*", type=Path, help="One daily version per Pacific slate")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sources = [p.read_bytes() for p in args.reports]
    report = summarize([json.loads(b) for b in sources])
    report["day_report_sha256"] = [hashlib.sha256(b).hexdigest() for b in sources]
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")
