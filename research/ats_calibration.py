"""Chronological ATS research replay for pregame exact-line margin-law quotes.

Input rows carry the event, league/sport, cohort, source model, settlement, signed
home spread, the three unconditional home probabilities, observed home margin,
four UTC clocks, and hashes binding the forecast, line receipt and result.
Pass an integer home-minus-away margin_pmf with support and masses to price any
integer or half line directly, or pass source-extracted exact-line probabilities
(p_home_loss, p_push, p_home_win) with the frozen forecast and capture hashes.
No odds or external market probabilities enter the fit. Each event is counted
once per cohort/model/settlement. A cutoff splits available results from later
decision clocks. This command does not register or publish forecasts.
"""
from collections import Counter, defaultdict
import hashlib
import math
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit, betaincinv

from models.common.discrete_research import digest, finite, identity, source_hash, stamp, vector, writer_clock

SCHEMA = "sports.exact_line_ats_replay.research.v1"
GROUP_KEYS = ("sport", "cohort", "model_id", "settlement")
PARAMETERS = tuple(i / 20 for i in range(5, 21))
MIN_RELIABILITY_BIN = 10  # Smaller populated bins are descriptive only.
MIN_HOLDOUT = 50  # Same minimum for a validation claim as the margin pipeline.
EXCLUDED_FINALS = {"community_reported", "provisional", "outside_scope", "timing_sensitivity"}


def _pregame(record):
    if record.get("market_input") is not False or record.get("probability_source") != "EXACT_LINE_MARGIN_DISTRIBUTION":
        raise ValueError("ATS_EXACT_LINE_MARKET_BLIND_FORECAST_REQUIRED")
    for field in ("forecast_sha256", "line_source_sha256"):
        source_hash(record[field])
    decision = max(stamp(record["forecast_at_utc"]), stamp(record["line_captured_at_utc"]))
    start = stamp(record["start_time_utc"])
    if decision >= start:
        raise ValueError("ATS_INVALID_CHRONOLOGY")
    line = finite(record["home_spread"])
    if not (2 * line).is_integer():
        raise ValueError("ATS_REQUIRES_INTEGER_MARGIN_AND_INTEGER_OR_HALF_LINE")
    fields = ("p_home_loss", "p_push", "p_home_win")
    if "margin_pmf" in record:
        law = record["margin_pmf"]
        support, pmf = vector(law["support"]), vector(law["masses"])
        if (support.shape != pmf.shape or not np.all(support == np.rint(support)) or
                not np.all(np.diff(support) > 0) or np.min(pmf) < 0 or
                not np.isclose(pmf.sum(), 1., atol=1e-8, rtol=0.)):
            raise ValueError("ATS_INVALID_MARGIN_PMF")
        adjusted = support + line
        masses = [float(pmf[mask].sum()) for mask in (adjusted < 0, adjusted == 0, adjusted > 0)]
        if any(k in record for k in fields):
            if not all(k in record for k in fields) or not np.allclose(
                    [finite(record[k]) for k in fields], masses, rtol=0., atol=1e-7):
                raise ValueError("ATS_QUOTE_MARGIN_PMF_MISMATCH")
    else:
        masses = [finite(record[k]) for k in fields]
    if (min(masses) < 0 or max(masses) > 1 or
            not math.isclose(sum(masses), 1., rel_tol=0, abs_tol=1e-7) or
            (not line.is_integer() and masses[1] != 0)):
        raise ValueError("ATS_INVALID_EXACT_LINE_PROBABILITIES")
    return decision, start, np.array(masses) / sum(masses)


def _row(record, cutoff):
    group = tuple(identity(record[k], k.upper()) for k in GROUP_KEYS)
    event_id = identity(record["event_id"], "EVENT_ID")
    status = record.get("final_status", "diagnostic")
    if status not in {"official", "diagnostic", *EXCLUDED_FINALS}:
        raise ValueError("ATS_UNKNOWN_FINAL_STATUS")
    if status in EXCLUDED_FINALS:
        return group, event_id, status, None
    decision, start, p = _pregame(record)
    source_hash(record["result_source_sha256"])
    final = stamp(record["result_available_at_utc"])
    if start >= final:
        raise ValueError("ATS_INVALID_CHRONOLOGY")
    margin = finite(record["actual_home_margin"])
    if not margin.is_integer():
        raise ValueError("ATS_REQUIRES_INTEGER_MARGIN_AND_INTEGER_OR_HALF_LINE")
    adjusted = margin + record["home_spread"]
    outcome = 0 if adjusted < 0 else 2 if adjusted > 0 else 1
    split = "train" if final < cutoff else "holdout" if decision >= cutoff else "embargo"
    return group, event_id, split, (record, p, outcome)


def _apply(probabilities, slope):
    """Symmetric monotone transform of both CDF cuts at the exact line."""
    if slope == 1:
        return probabilities.copy()
    loss = expit(slope * logit(probabilities[:, 0]))
    win = expit(slope * logit(probabilities[:, 2]))
    push = np.maximum(0., 1. - loss - win)
    push[probabilities[:, 1] == 0] = 0.
    result = np.column_stack((loss, push, win))
    return result / result.sum(axis=1, keepdims=True)


def _log_loss(observed_mass):
    if not len(observed_mass) or np.any(observed_mass <= 0):
        return None
    return float(-np.mean(np.log(observed_mass)))


def _calibration(p, y):
    # Fit intercept AND slope on decisive home outcomes. Complete or quasi-
    # separation has no finite unregularized maximum-likelihood solution.
    if len(set(y)) < 2 or len(set(p)) < 2 or np.any((p <= 0) | (p >= 1)):
        return None, None
    x = logit(p)
    a, b = x[y == 0], x[y == 1]
    if a.max() <= b.min() or b.max() <= a.min():
        return None, None
    design = np.column_stack((np.ones(len(p)), x))
    def objective(params):
        z = design @ params
        return np.mean(np.logaddexp(0, z) - y * z), design.T @ (expit(z) - y) / len(y)
    result = minimize(objective, [0., 1.], jac=True, method="BFGS", options={"gtol": 1e-8})
    if not result.success or not np.isfinite(result.x).all():
        return None, None
    return [float(v) for v in result.x]


def _scores(prob, y):
    observed_mass = prob[np.arange(len(y)), y]
    decisive = y != 1
    support = prob[:, 0] + prob[:, 2]
    valid = decisive & (support > 0)
    p = prob[valid, 2] / support[valid]
    targets = (y[valid] == 2).astype(int)
    confidence = np.maximum(p, 1 - p)
    correct = (p >= .5) == targets
    reliability = []
    bin_index = np.minimum(9, np.floor(10 * confidence + 1e-12).astype(int))
    for idx in range(5, 10):
        mask = bin_index == idx
        if np.any(mask):
            n, hits = int(mask.sum()), int(correct[mask].sum())
            interval = [float(betaincinv(hits, n - hits + 1, .025)) if hits else 0.,
                        float(betaincinv(hits + 1, n - hits, .975)) if hits < n else 1.]
            reliability.append({"lower": idx / 10, "n": n, "confidence": float(confidence[mask].mean()),
                                "hit_rate": hits / n, "hit_rate_exact_95_interval": interval,
                                "assessed": n >= MIN_RELIABILITY_BIN})
    missing = int(decisive.sum() - valid.sum())
    conditional_ll = _log_loss(np.where(targets == 1, p, 1 - p))
    intercept, slope = _calibration(p, targets)
    return {"n": len(y), "n_push": int((y == 1).sum()), "n_decisive": int(decisive.sum()),
            "zero_probability_outcomes": int((observed_mass == 0).sum()),
            "undefined_decisive_probabilities": missing,
            "push_rate": float(np.mean(y == 1)), "mean_p_push": float(prob[:, 1].mean()),
            "brier_three_way": float(np.mean(np.sum((prob - np.eye(3)[y])**2, axis=1))),
            "log_loss_three_way": _log_loss(observed_mass),
            "brier_decisive": float(np.mean((p - targets)**2)) if len(p) and not missing else None,
            "log_loss_decisive": conditional_ll if not missing else None,
            "calibration_intercept": intercept, "calibration_slope": slope,
            "preferred_side_reliability": reliability}


def _fit(train):
    p = np.array([r[1] for r in train])
    y = np.array([r[2] for r in train])
    if np.any(p[np.arange(len(y)), y] <= 0):
        return None
    # Grid is predefined. Tied objectives prefer the unaltered distribution.
    return min(reversed(PARAMETERS), key=lambda k: _log_loss(_apply(p, k)[np.arange(len(y)), y]))


def _bucket(line):
    line = abs(line)
    return "0_to_3.5" if line <= 3.5 else "4_to_7.5" if line <= 7.5 else "8_plus"


def _paired_brier_interval(test, raw, calibrated, outcomes):
    """Resample whole Pacific game days, with identical raw/challenger events."""
    blocks = defaultdict(list)
    for row, before, after, y in zip(test, raw, calibrated, outcomes):
        if y == 1:
            continue
        if before[0] + before[2] <= 0 or after[0] + after[2] <= 0:
            return {"interval_95": None, "reason": "UNDEFINED_CONDITIONAL_PROBABILITY"}
        date = stamp(row[0]["start_time_utc"]).astimezone(ZoneInfo("America/Los_Angeles")).date()
        b = before[2] / (before[0] + before[2])
        a = after[2] / (after[0] + after[2])
        blocks[date].append((a - int(y == 2))**2 - (b - int(y == 2))**2)
    report = {"n_game_days": len(blocks), "n_decisive": sum(map(len, blocks.values())),
              "interval_95": None, "mean_challenger_minus_raw": None}
    if not blocks:
        return report
    sums = np.array([sum(block) for block in blocks.values()])
    sizes = np.array([len(block) for block in blocks.values()])
    report["mean_challenger_minus_raw"] = float(sums.sum() / sizes.sum())
    # A single date has no between-day variation to resample.
    if len(blocks) >= 2:
        rng = np.random.default_rng(7)
        draws = []
        for _ in range(2000):
            ix = rng.integers(0, len(blocks), size=len(blocks))
            draws.append(sums[ix].sum() / sizes[ix].sum())
        report["interval_95"] = np.quantile(draws, [.025, .975]).tolist()
    return report


def _group_report(key, partitions, cutoff):
    train, test = partitions["train"], partitions["holdout"]
    report = {**dict(zip(GROUP_KEYS, key)), "fit_cutoff_utc": cutoff,
              "training_n": len(train), "holdout_n": len(test),
              "exclusions": {k: len(v) for k, v in partitions.items() if k not in {"train", "holdout"}},
              "fit_input_sha256": digest([r[0] for r in train]),
              "holdout_input_sha256": digest([r[0] for r in test]),
              "status": "HOLD", "reasons": [], "temperature_slope": None}
    report["final_status_counts"] = {k: dict(Counter(r[0].get("final_status", "diagnostic") for r in entries))
                                     for k, entries in (("train", train), ("holdout", test))}
    if test:
        p = np.array([r[1] for r in test])
        y = np.array([r[2] for r in test])
        raw = report["raw"] = _scores(p, y)
    if not train:
        report["reasons"].append("MISSING_TRAIN_OR_HOLDOUT")
        return report
    slope = _fit(train)
    if slope is None:
        report["reasons"].append("TRAINING_OUTCOME_HAS_ZERO_SUPPORT")
        return report
    report["temperature_slope"] = slope
    artifact = {**dict(zip(GROUP_KEYS, key)), "schema": "sports.exact_line_ats_calibrator.research.v1",
                "fit_cutoff_utc": cutoff, "training_n": len(train), "training_events": [r[0]["event_id"] for r in train],
                "training_sha256": report["fit_input_sha256"], "temperature_slope": slope,
                "action_authority": False, "code_sha256": _code_hash()}
    artifact["procedure_sha256"] = digest(artifact)
    artifact["created_at_utc"] = writer_clock()
    artifact["artifact_sha256"] = digest(artifact)
    report["calibrator"] = artifact
    if not test:
        report["reasons"].append("MISSING_TRAIN_OR_HOLDOUT")
        return report
    cp = _apply(p, slope)
    cal = report["challenger"] = _scores(cp, y)
    report["day_clustered_decisive_brier_delta"] = _paired_brier_interval(test, p, cp, y)
    test_buckets = np.array([_bucket(r[0]["home_spread"]) for r in test])
    report["by_absolute_home_line"] = {
        k: {"raw": _scores(p[test_buckets == k], y[test_buckets == k]),
            "challenger": _scores(cp[test_buckets == k], y[test_buckets == k])}
        for k in sorted(set(test_buckets))}
    report["holdout_quotes"] = [
        {"event_id": r[0]["event_id"], "home_spread": r[0]["home_spread"],
         "final_status": r[0].get("final_status", "diagnostic"),
         "home_outcome": ("loss", "push", "win")[r[2]],
         "calibrator_existed_at_forecast_cutoff": stamp(artifact["created_at_utc"]) <= stamp(r[0]["forecast_at_utc"]),
         "p_home_loss": float(c[0]), "p_push": float(c[1]), "p_home_win": float(c[2])}
        for r, c in zip(test, cp)]
    bins = [b for b in cal["preferred_side_reliability"] if b["lower"] >= .6]
    gates = {
        "official_finals": all(r[0].get("final_status") == "official" for r in train + test),
        "holdout_size": cal["n_decisive"] >= MIN_HOLDOUT,
        "brier_below_quarter": cal["brier_decisive"] is not None and cal["brier_decisive"] < .25,
        "log_loss_below_0.693": cal["log_loss_decisive"] is not None and cal["log_loss_decisive"] < .693,
        "slope_in_range": cal["calibration_slope"] is not None and .8 <= cal["calibration_slope"] <= 1.2,
        "overconfidence_within_10pp": (all(b["confidence"] - b["hit_rate"] <= .1 + 1e-12 for b in bins)
                                       if bins and all(b["assessed"] for b in bins) else None),
        "beats_raw_decisive": all(cal[m] is not None and raw[m] is not None and cal[m] < raw[m]
                                 for m in ("brier_decisive", "log_loss_decisive")),
        "three_way_scores_no_worse": all(cal[m] is not None and raw[m] is not None and cal[m] <= raw[m]
                                         for m in ("brier_three_way", "log_loss_three_way")),
    }
    report["gates"] = gates
    report["reasons"] = [k for k, passed in gates.items() if not passed]
    if not report["reasons"]:
        report["status"] = "PASSED_RESEARCH_SCREEN"
    return report


def _code_hash():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def apply_ats(rows, *, model):
    """Score pregame quotes with one fitted, scoped research calibrator."""
    body = dict(model)
    fingerprint = body.pop("artifact_sha256", None)
    if (body.get("schema") != "sports.exact_line_ats_calibrator.research.v1"
            or body.get("action_authority") is not False or body.get("code_sha256") != _code_hash()
            or digest(body) != fingerprint or body.get("temperature_slope") not in PARAMETERS):
        raise ValueError("ATS_INVALID_CALIBRATOR")
    created = stamp(body["created_at_utc"])
    seen = set()
    trained = set(model["training_events"])
    quotes = []
    for row in rows:
        eid = identity(row["event_id"], "EVENT_ID")
        if eid in seen or eid in trained:
            raise ValueError("ATS_EVENT_REUSED")
        seen.add(eid)
        if any(row[k] != model[k] for k in GROUP_KEYS):
            raise ValueError("ATS_CALIBRATOR_SCOPE_MISMATCH")
        decision, _, p = _pregame(row)
        if decision < stamp(model["fit_cutoff_utc"]):
            raise ValueError("ATS_FUTURE_FIT")
        loss, push, win = _apply(p[None, :], model["temperature_slope"])[0].tolist()
        quotes.append({**{k: row[k] for k in (*GROUP_KEYS, "event_id", "home_spread", "forecast_sha256",
                                               "line_source_sha256", "forecast_at_utc", "line_captured_at_utc",
                                               "start_time_utc")},
                       "calibrator_existed_at_forecast_cutoff": created <= stamp(row["forecast_at_utc"]),
                       "calibrator_existed_at_quote_decision": created <= decision,
                       "p_home_loss": loss, "p_push": push, "p_home_win": win})
    if not quotes:
        raise ValueError("EMPTY_ATS_REPLAY")
    return {"schema": "sports.exact_line_ats_quotes.research.v1", "status": "RESEARCH_ONLY",
            "calibrator_sha256": fingerprint, "action_authority": False, "prospective_grade_eligible": False,
            "quotes": quotes}


def evaluate_ats(rows, *, cutoff):
    """Fit older completed events, evaluate exact pregame lines on later events."""
    as_of = stamp(cutoff)
    partitions = defaultdict(lambda: defaultdict(list))
    seen = set()
    for record in rows:
        group, eid, split, entry = _row(record, as_of)
        if (group, eid) in seen:
            raise ValueError("DUPLICATE_ATS_EVENT_WITHIN_COHORT")
        seen.add((group, eid))
        partitions[group][split].append(entry)
    if not seen:
        raise ValueError("EMPTY_ATS_REPLAY")
    reports = []
    for key, parts in sorted(partitions.items()):
        for split in ("train", "holdout"):
            parts[split].sort(key=lambda r: r[0]["event_id"])
        reports.append(_group_report(key, parts, cutoff))
    return {"schema": SCHEMA, "status": "RESEARCH_ONLY", "action_authority": False,
            "prospective_grade_eligible": False, "code_sha256": _code_hash(),
            "fit_objective": "EXACT_LINE_WIN_PUSH_LOSS_LOG_LOSS", "slope_grid": PARAMETERS,
            "holdout_minimum_decisive_events": MIN_HOLDOUT, "minimum_per_populated_high_bin": MIN_RELIABILITY_BIN,
            "reports": reports}
