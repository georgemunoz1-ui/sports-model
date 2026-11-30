"""ATS earn-or-die: agent performance ledger with uncertainty.

Append-only JSONL ledger (AGENTS.md R3/R6): one sealed JSON object per line,
each record carrying a terminal ``record_sha256`` self-hash over its content
(canonical JSON via models.common.discrete_research.digest). Frozen records
stay frozen; corrections are append-only successor records. ``verify_ledger``
recomputes every self-hash, so any altered historical line is tamper-evident.

Four independent predictive evaluation dimensions are maintained and blended
into a composite only over the dimensions PRESENT for a record set:

  settlement_brier     - unconditional Brier score of the cover probability
  settlement_log_loss  - conditional log loss (conditional basis named per row)
  margin_crps          - CRPS of the margin distribution (None when the agent
                         produced no eligible margin distribution)
  clv                  - closing line value (None when no comparable closing
                         quote exists; basis named per row)

Simulated/paper ROI is tracked SEPARATELY and is never blended into the
predictive composite: ROI conflates predictive skill with stake sizing and
market selection.

PILOT_WEIGHTS are PILOT values — chosen for the pilot cohort, NOT validated.
"""
from __future__ import annotations

import json
import math
import statistics
from pathlib import Path

from models.common import discrete_research as D

LEDGER_SCHEMA = "ats_agent_ledger.v1"

# PILOT composite weights (pilot, not validated). Simulated ROI is excluded by
# design and never enters this composite.
PILOT_WEIGHTS = {
    "settlement_brier": 0.35,
    "settlement_log_loss": 0.30,
    "margin_crps": 0.20,
    "clv": 0.15,
}

# PROVISIONAL sample-count bands. Actual retirement/promotion eligibility must
# depend on a power analysis and dependence-adjusted uncertainty (correlated
# fixtures, repeated teams, selection effects), not merely a fixed count.
SAMPLE_BANDS = (
    (0, 99, "LEARNING"),
    (100, 249, "PROVISIONAL"),
    (250, 499, "DEGRADATION_REVIEW"),
    (500, 999, "RETIREMENT_OR_PROMOTION_REVIEW"),
    (1000, None, "STABILITY_ASSESSMENT"),
)
BAND_NOTE = (
    "PROVISIONAL: sample bands are fixed-count pilot thresholds only. Real "
    "retirement/promotion eligibility requires a power analysis and "
    "dependence-adjusted uncertainty (correlated fixtures, repeated teams, "
    "selection effects, multiple comparisons), not merely n crossing a band."
)
INTERVAL_NOTE = (
    "Independent-binomial Wilson score interval. It IGNORES correlated "
    "fixtures, repeated teams, selection effects and multiple comparisons "
    "(doc section 7); real validation requires dependence adjustment (e.g. "
    "slate-clustered intervals)."
)

WILSON_Z = 1.959963984540054  # 97.5th percentile of the standard normal

RESULTS = ("COVER", "PUSH", "LOSS")

_RECORD_FIELDS = (
    "schema", "agent_id", "claim_id", "event_id", "league",
    "committed_at_utc", "settled_at_utc", "result",
    "unconditional_brier", "conditional_log_loss", "conditional_basis",
    "margin_crps", "clv", "clv_basis", "paper_roi_units",
)


def _finite_or_none(value, code: str):
    if value is None:
        return None
    return D.finite(value)


def _validate_record(record: dict) -> None:
    if not isinstance(record, dict):
        raise ValueError(f"ATS_LEDGER_RECORD: expected dict, got {record!r}")
    missing = [k for k in _RECORD_FIELDS if k not in record]
    if missing:
        raise ValueError(f"ATS_LEDGER_SCHEMA: record missing fields {missing}")
    if record["schema"] != LEDGER_SCHEMA:
        raise ValueError(
            f"ATS_LEDGER_SCHEMA: expected {LEDGER_SCHEMA}, got {record['schema']!r}")
    for key in ("agent_id", "claim_id", "event_id", "league"):
        if not isinstance(record[key], str) or not record[key]:
            raise ValueError(f"ATS_LEDGER_FIELD: {key} must be a non-empty string")
    D.stamp(record["committed_at_utc"])
    D.stamp(record["settled_at_utc"])
    if record["result"] not in RESULTS:
        raise ValueError(f"ATS_LEDGER_RESULT: expected one of {RESULTS}, "
                         f"got {record['result']!r}")
    D.finite(record["unconditional_brier"])
    _finite_or_none(record["conditional_log_loss"], "ATS_LEDGER_FIELD")
    if not isinstance(record["conditional_basis"], str) or not record["conditional_basis"]:
        raise ValueError("ATS_LEDGER_FIELD: conditional_basis must name the "
                         "conditioning basis (e.g. 'conditional on the claim line')")
    _finite_or_none(record["margin_crps"], "ATS_LEDGER_FIELD")
    _finite_or_none(record["clv"], "ATS_LEDGER_FIELD")
    if record["clv"] is not None and not record["clv_basis"]:
        raise ValueError("ATS_LEDGER_FIELD: clv requires a named clv_basis")
    D.finite(record["paper_roi_units"])


def seal_record(record: dict) -> dict:
    """Validate a record and append its terminal record_sha256 self-hash."""
    if "record_sha256" in record:
        raise ValueError("ATS_LEDGER_ALREADY_SEALED: record already carries record_sha256")
    _validate_record(record)
    sealed = dict(record)
    sealed["record_sha256"] = D.digest(record)
    return sealed


def _record_sha_ok(record: dict) -> bool:
    sha = record.get("record_sha256")
    if not isinstance(sha, str):
        return False
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    return D.digest(body) == sha


def append_record(path, record: dict) -> None:
    """Append ONE sealed record to the JSONL ledger at path. Append-only.

    Seals the record if it is not already sealed. Refuses a path that exists
    but is not valid JSONL of ledger records (ATS_LEDGER_NOT_JSONL) so a
    ledger can never be silently appended onto foreign content.
    """
    p = Path(path)
    if p.exists():
        if not p.is_file():
            raise ValueError(f"ATS_LEDGER_NOT_JSONL: {p} exists and is not a file")
        for lineno, line in enumerate(p.read_text().splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"ATS_LEDGER_NOT_JSONL: {p} line {lineno} is not JSON: {exc}") from exc
            if not isinstance(row, dict) or row.get("schema") != LEDGER_SCHEMA:
                raise ValueError(
                    f"ATS_LEDGER_NOT_JSONL: {p} line {lineno} is not a "
                    f"{LEDGER_SCHEMA} record")
    sealed = record if "record_sha256" in record else seal_record(record)
    if not _record_sha_ok(sealed):
        raise ValueError("ATS_LEDGER_HASH_MISMATCH: record_sha256 does not match content")
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(sealed, sort_keys=True, separators=(",", ":"),
                            allow_nan=False) + "\n")


def verify_ledger(path) -> dict:
    """Re-read every line and recompute each record_sha256 (tamper evidence)."""
    p = Path(path)
    rows = valid = 0
    corrupt: list[int] = []
    if not p.exists():
        return {"rows": 0, "valid": 0, "corrupt": []}
    for lineno, line in enumerate(p.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        rows += 1
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            corrupt.append(lineno)
            continue
        if isinstance(row, dict) and _record_sha_ok(row):
            valid += 1
        else:
            corrupt.append(lineno)
    return {"rows": rows, "valid": valid, "corrupt": corrupt}


def sample_band(n: int) -> str:
    """PROVISIONAL fixed-count band for a settled-sample size (see BAND_NOTE)."""
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError(f"ATS_LEDGER_SAMPLE_N: expected int >= 0, got {n!r}")
    for lo, hi, band in SAMPLE_BANDS:
        if n >= lo and (hi is None or n <= hi):
            return band
    raise ValueError(f"ATS_LEDGER_SAMPLE_N: no band for {n!r}")  # unreachable


def _wilson_interval(covers: int, n: int) -> dict:
    """Wilson score interval on a binomial rate. See INTERVAL_NOTE.

    The exact Wilson bounds can land ON 0.0/1.0 (e.g. covers == n gives an
    upper bound of exactly 1). Bounds are clamped just inside the open unit
    interval so downstream log/odds consumers never see an endpoint.
    """
    if n <= 0:
        return {"low": None, "high": None}
    z = WILSON_Z
    p = covers / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    low = min(max(center - half, 0.0), 1.0)
    high = min(max(center + half, 0.0), 1.0)
    if low <= 0.0:
        low = math.nextafter(0.0, 1.0)
    if high >= 1.0:
        high = math.nextafter(1.0, 0.0)
    return {"low": low, "high": high}


def _mean_present(records: list[dict], key: str):
    vals = [float(r[key]) for r in records if r.get(key) is not None]
    return (statistics.fmean(vals) if vals else None), len(vals)


def agent_summary(records: list[dict], *, weights: dict = PILOT_WEIGHTS) -> dict:
    """Aggregate one agent's sealed records, chronologically, with uncertainty.

    The composite is a weighted mean over the PRESENT predictive dimensions
    only. Missing dimensions are NEVER silently redistributed: a model without
    an eligible margin distribution or a comparable closing quote contributes
    None to that dimension, and the renormalization is explicit in
    composite_basis. Paper ROI is reported separately and never blended in.
    """
    rows = sorted((dict(r) for r in records),
                  key=lambda r: (str(r.get("settled_at_utc", "")),
                                 str(r.get("committed_at_utc", ""))))
    for r in rows:
        if r.get("schema") != LEDGER_SCHEMA:
            raise ValueError(
                f"ATS_LEDGER_SCHEMA: expected {LEDGER_SCHEMA}, got {r.get('schema')!r}")
        if r.get("result") not in RESULTS:
            raise ValueError(
                f"ATS_LEDGER_RESULT: expected one of {RESULTS}, got {r.get('result')!r}")

    n_settled = len(rows)
    n_pushes = sum(1 for r in rows if r["result"] == "PUSH")
    covers = sum(1 for r in rows if r["result"] == "COVER")
    losses = sum(1 for r in rows if r["result"] == "LOSS")
    n_decisions = covers + losses

    wilson = _wilson_interval(covers, n_decisions)

    mean_brier, _ = _mean_present(rows, "unconditional_brier")
    mean_log_loss, _ = _mean_present(rows, "conditional_log_loss")
    mean_crps, _ = _mean_present(rows, "margin_crps")
    mean_clv, _ = _mean_present(rows, "clv")
    means = {
        "settlement_brier": mean_brier,
        "settlement_log_loss": mean_log_loss,
        "margin_crps": mean_crps,
        "clv": mean_clv,
    }

    used: dict[str, float] = {}
    missing: list[str] = []
    for name in weights:
        if name not in means:
            raise ValueError(f"ATS_LEDGER_WEIGHT: unknown metric {name!r}")
        if means[name] is None:
            missing.append(name)
        else:
            used[name] = float(weights[name])
    weight_sum = sum(used.values())
    if weight_sum > 0.0:
        composite = sum(means[name] * w for name, w in used.items()) / weight_sum
    else:
        composite = None
    composite_basis = {
        "used": used,
        "renormalized": bool(missing) and bool(used),
        "missing": missing,
    }

    paper_roi_units = sum(float(r["paper_roi_units"]) for r in rows)
    # Flat 1-unit stake per DECISION; pushes refund (net 0) and stake nothing.
    stakes = float(n_decisions)
    paper_roi_pct = (100.0 * paper_roi_units / stakes) if stakes > 0 else None

    return {
        "n_settled": n_settled,
        "n_decisions": n_decisions,
        "n_pushes": n_pushes,
        "record": f"{covers}-{losses}-{n_pushes}",
        "cover_rate_ex_push": (covers / n_decisions) if n_decisions else None,
        "wilson_95": wilson,
        "interval_note": INTERVAL_NOTE,
        "mean_unconditional_brier": mean_brier,
        "mean_conditional_log_loss": mean_log_loss,
        "mean_margin_crps": mean_crps,
        "mean_clv": mean_clv,
        "composite": composite,
        "composite_basis": composite_basis,
        "paper_roi_units": paper_roi_units,
        "paper_roi_pct": paper_roi_pct,
        "sample_band": sample_band(n_settled),
        "band_note": BAND_NOTE,
    }


def compare_to_benchmark(records: list[dict], *,
                         benchmark_loss: float = 0.6931471805599453) -> dict:
    """Reward predictive skill rather than winning alone (doc section 4).

    Per settled non-push row carrying a conditional log loss, the reward is
    benchmark_loss - agent_loss (positive = beats the benchmark, default the
    log loss of a constant 0.5 forecaster, ln 2). Reports the mean matched
    reward with a normal-approximation interval (independent-row assumption;
    same dependence caveats as INTERVAL_NOTE).
    """
    benchmark_loss = D.finite(benchmark_loss)
    rewards = [
        benchmark_loss - float(r["conditional_log_loss"])
        for r in records
        if r.get("result") != "PUSH" and r.get("conditional_log_loss") is not None
    ]
    n = len(rewards)
    if n == 0:
        return {"n": 0, "mean_reward": None,
                "ci95": {"low": None, "high": None}, "positive": False,
                "benchmark_loss": benchmark_loss, "interval_note": INTERVAL_NOTE}
    mean = statistics.fmean(rewards)
    sd = statistics.stdev(rewards) if n >= 2 else 0.0
    half = WILSON_Z * sd / math.sqrt(n)
    return {
        "n": n,
        "mean_reward": mean,
        "ci95": {"low": mean - half, "high": mean + half},
        "positive": mean > 0.0,
        "benchmark_loss": benchmark_loss,
        "interval_note": INTERVAL_NOTE,
    }
