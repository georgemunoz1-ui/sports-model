"""ATS earn-or-die: agent survival gates and the separate integrity quarantine.

Research-only module (wagering authority OFF). Pure gate logic plus an
append-only decision log; no import side effects, no ``os.chdir``. Does NOT
import any other ``ats.*`` module or any harness module.

Design doc section 6: agents lose ensemble weight for DEMONSTRATED predictive
underperformance and are QUARANTINED for integrity violations. These are two
separate pathways. Ordinary forecasting errors, insufficient evidence, and
fabricated claims must NOT receive the same consequences:

* Integrity violations (a confirmed fabricated quote, altered forecast hash,
  leakage, or timestamp manipulation) quarantine the agent REGARDLESS of
  performance. Quarantine is not a performance state and is tracked
  separately (:data:`QUARANTINED`).
* Retirement requires DEMONSTRATED OUT-OF-SAMPLE underperformance
  (``retire_brier`` breached with n >= 500 on out-of-sample forecasts) --
  never in-sample results and never a raw win-rate argument.
* Insufficient evidence (small n, missing loss summary) keeps the agent in a
  learning/shadow posture; it is not punished.

Gate semantics vocabulary (states, evidence-tagged decisions, sealed
append-only records) mirrors the repo's harness gate conventions; this module
is standalone and imports nothing from ``harness``.
"""

from __future__ import annotations

import hashlib
import json
import os

__all__ = [
    "STATES",
    "QUARANTINED",
    "INTEGRITY_VIOLATIONS",
    "DEFAULT_CRITERIA",
    "CRITERIA_NOTE",
    "SAMPLE_BANDS",
    "SAMPLE_BANDS_NOTE",
    "digest",
    "seal_decision",
    "sample_band",
    "research_only_continuation",
    "evaluate_survival",
    "decision_log_append",
    "verify_decisions",
]

STATES = ("NEW", "LEARNING", "ACTIVE", "WARNING", "PROBATION", "RETIRED")

# Integrity quarantine is a SEPARATE pathway, deliberately not a member of
# STATES: it is not a performance judgement and no forecast quality moves an
# agent into or out of it.
QUARANTINED = "QUARANTINED"

INTEGRITY_VIOLATIONS = (
    "FABRICATED_QUOTE",
    "ALTERED_FORECAST_HASH",
    "LEAKAGE",
    "TIMESTAMP_MANIPULATION",
)

# Frozen defaults; callers may override per evaluation, but the criteria used
# are FROZEN for that evaluation and pinned into the decision evidence via
# their sha256 digest.
DEFAULT_CRITERIA = {
    "min_n_active": 100,      # below => NEW/LEARNING, shadow execution
    "warning_brier": 0.25,    # mean unconditional brier above => WARNING (n >= min_n_active)
    "probation_brier": 0.28,  # sustained above => PROBATION
    "retire_brier": 0.30,     # AND n >= retire_min_n AND out_of_sample => RETIRED
    "retire_min_n": 500,
    "promote_brier": 0.18,    # with n >= promote_min_n => ACTIVE promotion path
    "promote_min_n": 250,
}

CRITERIA_NOTE = (
    "Retirement eligibility depends on power analysis and dependence-adjusted "
    "uncertainty, not fixed counts alone"
)

# Provisional sample-size bands (power analysis required before these drive
# anything binding). (lo, hi, label); hi=None means unbounded.
SAMPLE_BANDS = (
    (0, 99, "LEARNING"),
    (100, 249, "PROVISIONAL"),
    (250, 499, "DEGRADATION_REVIEW"),
    (500, 999, "RETIREMENT_OR_PROMOTION_REVIEW"),
    (1000, None, "STABILITY_ASSESSMENT"),
)
SAMPLE_BANDS_NOTE = "provisional bands; power analysis required"


# ---------------------------------------------------------------------------
# Sealing (mirrors the repo's canonical digest: sha256 over sorted-key,
# compact-separator JSON -- same construction as harness anchor_verify)
# ---------------------------------------------------------------------------
def digest(obj) -> str:
    """Canonical sha256 hex digest of a JSON-serialisable object."""
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(blob).hexdigest()


def seal_decision(decision: dict) -> dict:
    """Return a copy of ``decision`` sealed with its ``decision_sha256``.

    The digest covers every field except ``decision_sha256`` itself, so any
    post-hoc edit to a logged decision is detectable by
    :func:`verify_decisions`. The input dict is not mutated.
    """
    body = {k: v for k, v in decision.items() if k != "decision_sha256"}
    sealed = dict(body)
    sealed["decision_sha256"] = digest(body)
    return sealed


# ---------------------------------------------------------------------------
# Sample bands
# ---------------------------------------------------------------------------
def sample_band(n: int) -> str:
    """Provisional sample-size band label for n graded forecasts."""
    n = int(n)
    if n < 0:
        raise ValueError(f"ATS_GATES_BAD_N: n must be >= 0, got {n}")
    for lo, hi, label in SAMPLE_BANDS:
        if n >= lo and (hi is None or n <= hi):
            return label
    raise AssertionError("unreachable: SAMPLE_BANDS do not cover n")  # pragma: no cover


# ---------------------------------------------------------------------------
# Research-only continuation
# ---------------------------------------------------------------------------
def research_only_continuation(current_state: str) -> dict:
    """Execution posture for an agent, by state.

    RETIRED is terminal for ensemble influence, not for research: retired
    agents continue research-only shadow forecasting. QUARANTINED agents also
    continue shadow execution (their forecasts remain useful as evidence) but
    may NOT submit official claims -- ``official_units`` is hard-pinned to
    0.0. All other states execute normally.
    """
    if current_state in ("RETIRED", QUARANTINED):
        out = {
            "research_only": True,
            "shadow_execution": True,
            # Retired/quarantined agents stake nothing official; quarantined
            # agents additionally may not submit official claims at all.
            "official_units": 0.0,
            "state": current_state,
        }
        if current_state == QUARANTINED:
            out["official_claims"] = "BARRED"
            out["note"] = ("integrity quarantine: shadow forecasting continues as "
                           "evidence; official claim submission is barred")
        else:
            out["note"] = ("retirement is terminal for ensemble influence only; "
                           "research-only shadow forecasting continues")
        return out
    return {
        "research_only": False,
        "shadow_execution": False,
        "state": current_state,
    }


# ---------------------------------------------------------------------------
# Survival gate
# ---------------------------------------------------------------------------
def _merged_criteria(criteria: dict | None) -> dict:
    merged = dict(DEFAULT_CRITERIA)
    if criteria:
        unknown = set(criteria) - set(DEFAULT_CRITERIA)
        if unknown:
            raise ValueError(f"ATS_GATES_UNKNOWN_CRITERIA: {sorted(unknown)}")
        merged.update(criteria)
    return merged


def evaluate_survival(*, agent_id, current_state, summary: dict,
                      integrity_flags: list[str], criteria: dict,
                      now_utc: str, policy_version: str) -> dict:
    """Pure survival-gate evaluation. Returns a sealed GateDecision dict.

    Parameters
    ----------
    agent_id, current_state:
        Who is being evaluated and from which performance state
        (``current_state`` must be one of :data:`STATES` or
        :data:`QUARANTINED`; the from-state never gates the outcome -- the
        evidence does).
    summary:
        Evidence dict. Recognised keys: ``n`` (graded forecast count),
        ``mean_brier`` (mean unconditional Brier score, or None when no
        evaluable sample exists), ``out_of_sample`` (bool; True only when the
        summary is computed on out-of-sample forecasts).
    integrity_flags:
        Confirmed integrity flags. ANY flag in :data:`INTEGRITY_VIOLATIONS`
        quarantines the agent immediately, bypassing all performance logic.
        Unrecognised flags are recorded in the evidence but do not
        quarantine -- only the four named violations carry that consequence.
    criteria:
        Overrides for :data:`DEFAULT_CRITERIA`; merged and FROZEN for this
        evaluation, and pinned into the evidence by digest.
    now_utc, policy_version:
        Stamped onto the decision (R8: decisions retain timestamps).

    Transition logic (each decision lists reasons naming the criterion):

    1. Any confirmed integrity violation -> QUARANTINED, regardless of
       performance. This bypasses everything else.
    2. ``n < min_n_active`` -> LEARNING (insufficient evidence; shadow
       execution, not punishment).
    3. ``mean_brier`` missing -> stay in ``current_state``
       (INSUFFICIENT_EVIDENCE; ordinary absence of evidence is not an error).
    4. ``mean_brier >= retire_brier`` AND ``n >= retire_min_n`` AND
       ``out_of_sample`` -> RETIRED. Retirement requires demonstrated
       OUT-OF-SAMPLE underperformance -- never in-sample results, never a
       raw win-rate argument. The same numbers without the out-of-sample
       flag fall through to PROBATION.
    5. ``mean_brier >= probation_brier`` -> PROBATION.
    6. ``mean_brier >= warning_brier`` -> WARNING.
    7. ``n >= promote_min_n`` AND ``mean_brier < promote_brier`` -> ACTIVE
       (promotion path).
    8. Otherwise (n sufficient, brier below the warning threshold) -> ACTIVE.
    """
    if current_state not in STATES and current_state != QUARANTINED:
        raise ValueError(f"ATS_GATES_BAD_STATE: {current_state!r} is not a known state")
    if not isinstance(now_utc, str) or not now_utc.strip():
        raise ValueError("ATS_GATES_NO_TIMESTAMP: now_utc is required (R8)")
    summary = dict(summary or {})
    crit = _merged_criteria(criteria)

    n = int(summary.get("n", 0) or 0)
    brier = summary.get("mean_brier")
    brier = None if brier is None else float(brier)
    oos = bool(summary.get("out_of_sample", False))

    reasons: list[str] = []
    evidence: list[str] = [
        f"criteria_sha256:{digest(crit)}",
        f"n:{n}",
        f"mean_brier:{'NONE' if brier is None else brier}",
        f"out_of_sample:{oos}",
        f"sample_band:{sample_band(n)}",
    ]

    confirmed = [f for f in (integrity_flags or []) if f in INTEGRITY_VIOLATIONS]
    unrecognised = [f for f in (integrity_flags or []) if f not in INTEGRITY_VIOLATIONS]
    if unrecognised:
        evidence.append(f"unrecognised_flags:{sorted(unrecognised)}")

    if confirmed:
        to_state = QUARANTINED
        for flag in confirmed:
            reasons.append(
                f"INTEGRITY_VIOLATION: {flag} -- quarantine bypasses all "
                "performance evaluation; integrity is a separate pathway"
            )
    elif n < crit["min_n_active"]:
        to_state = "LEARNING"
        reasons.append(
            f"N_BELOW_MIN_ACTIVE: n={n} < min_n_active={crit['min_n_active']}; "
            "insufficient evidence -- shadow execution, no performance consequence"
        )
    elif brier is None:
        to_state = current_state if current_state != QUARANTINED else QUARANTINED
        reasons.append(
            "INSUFFICIENT_EVIDENCE: no mean_brier in summary; insufficient "
            "evidence is not underperformance -- state unchanged"
        )
    elif (brier >= crit["retire_brier"] and n >= crit["retire_min_n"] and oos):
        to_state = "RETIRED"
        reasons.append(
            f"RETIRE_OUT_OF_SAMPLE: mean_brier={brier} >= retire_brier="
            f"{crit['retire_brier']} with n={n} >= retire_min_n="
            f"{crit['retire_min_n']} on out-of-sample forecasts; "
            + CRITERIA_NOTE
        )
    elif brier >= crit["probation_brier"]:
        to_state = "PROBATION"
        reasons.append(
            f"PROBATION_BRIER: mean_brier={brier} >= probation_brier="
            f"{crit['probation_brier']} (n={n})"
        )
        if brier >= crit["retire_brier"] and not (n >= crit["retire_min_n"] and oos):
            reasons.append(
                "RETIREMENT_BARRED: retire_brier breached but retirement "
                "requires n >= retire_min_n AND demonstrated out-of-sample "
                "underperformance -- never in-sample or win-rate evidence"
            )
    elif brier >= crit["warning_brier"]:
        to_state = "WARNING"
        reasons.append(
            f"WARNING_BRIER: mean_brier={brier} >= warning_brier="
            f"{crit['warning_brier']} (n={n})"
        )
    elif n >= crit["promote_min_n"] and brier < crit["promote_brier"]:
        to_state = "ACTIVE"
        reasons.append(
            f"PROMOTE_BRIER: mean_brier={brier} < promote_brier="
            f"{crit['promote_brier']} with n={n} >= promote_min_n="
            f"{crit['promote_min_n']}"
        )
    else:
        to_state = "ACTIVE"
        reasons.append(
            f"MEETS_PERFORMANCE_BAR: mean_brier={brier} < warning_brier="
            f"{crit['warning_brier']} with n={n} >= min_n_active="
            f"{crit['min_n_active']}"
        )

    return seal_decision({
        "agent_id": agent_id,
        "from_state": current_state,
        "to_state": to_state,
        "reasons": reasons,
        "evidence": evidence,
        "decided_at_utc": now_utc,
        "policy_version": str(policy_version),
    })


# ---------------------------------------------------------------------------
# Append-only decision log (R6)
# ---------------------------------------------------------------------------
def decision_log_append(path, decision: dict) -> dict:
    """Append a sealed decision to a JSONL log (append-only, R6).

    The decision is sealed if it does not already carry a
    ``decision_sha256``; the sealed record is returned. Parent directories
    are created. Existing log lines are never modified.
    """
    sealed = decision if decision.get("decision_sha256") else seal_decision(decision)
    path = os.fspath(path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(sealed, sort_keys=True, default=str) + "\n")
    return sealed


def verify_decisions(path) -> dict:
    """Recompute every digest in a decision log; report any tampering.

    Mirrors ledger-verify semantics: each line's ``decision_sha256`` must
    equal :func:`digest` of the line's remaining fields. Returns
    ``{"ok": bool, "n": int, "failures": [{"line", "reason"}]}`` with
    1-based line numbers. A missing file is ok-with-zero-records (the log
    simply has no decisions yet); an unreadable or unparseable line is a
    failure, never silently skipped.
    """
    path = os.fspath(path)
    if not os.path.exists(path):
        return {"ok": True, "n": 0, "failures": []}
    failures: list[dict] = []
    n = 0
    with open(path, "r", encoding="utf-8") as fh:
        for i, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            n += 1
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                failures.append({"line": i, "reason": f"UNPARSEABLE: {exc}"})
                continue
            stored = record.get("decision_sha256")
            body = {k: v for k, v in record.items() if k != "decision_sha256"}
            if not stored:
                failures.append({"line": i, "reason": "MISSING_DECISION_SHA256"})
            elif stored != digest(body):
                failures.append({"line": i, "reason": "DIGEST_MISMATCH"})
    return {"ok": not failures, "n": n, "failures": failures}
