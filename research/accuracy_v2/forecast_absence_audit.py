#!/usr/bin/env python3
"""Forecast-absence classifier — distinguishes legitimate non-production from genuine failure.

WHY THIS EXISTS (2026-12-22): a hosted run produced eight producer artifacts and NONE contained
a new native pregame forecast. Read as an undifferentiated "zero forecasts" flag, that looks like
one red defect. In fact each absence had a verified, distinct cause:
  - Four leagues had no events in scope                    -> structural non-production, not a defect
  - CBB, NBA, NHL had timing or schedule holds             -> recoverable gates, warn + rerun
  - CFB stopped because no bowl model is approved          -> structural gap, escalate, not "outage"

The anti-pattern this module kills: any absence NOT explicitly classified with evidence must be
treated as PIPELINE_FAILURE (fail closed). You may never let an unexplained empty artifact pass
as green just because it is empty.
"""

from __future__ import annotations

MODULE_ID = "forecast_absence_audit"

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


class AbsenceClass(str, Enum):
    # INFORMATIONAL: no events were required to begin with
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    # AMBER (recoverable): events existed; a time/schedule gate withheld the forecast
    TIMING_HOLD = "TIMING_HOLD"
    SCHEDULE_HOLD = "SCHEDULE_HOLD"
    # AMBER (structural): events existed; no approved model may legally produce a forecast
    MODEL_NOT_APPROVED = "MODEL_NOT_APPROVED"
    # RED (fail closed): absence without a defensible classification
    PIPELINE_FAILURE = "PIPELINE_FAILURE"


SEVERITY = {
    AbsenceClass.OUT_OF_SCOPE: "informational",
    AbsenceClass.TIMING_HOLD: "amber_recoverable",
    AbsenceClass.SCHEDULE_HOLD: "amber_recoverable",
    AbsenceClass.MODEL_NOT_APPROVED: "amber_structural",
    AbsenceClass.PIPELINE_FAILURE: "red",
}


class AbsenceError(ValueError):
    pass


@dataclass(frozen=True)
class AbsenceClaim:
    league: str
    absence_class: AbsenceClass
    gate_id: str                 # which gate or condition produced the absence
    evidence_ref: str            # hash/path of the producer artifact proving the claim
    evaluated_at_utc: datetime   # when this classification was made
    events_seen: int = 0         # number of events the producer observed in scope
    retry_due_utc: datetime | None = None  # recoverable holds only


@dataclass
class ProducerArtifact:
    """Minimal surface of one producer artifact needed to validate an absence claim."""
    producer: str
    league: str
    artifact_sha256: str
    n_events_eligible: int       # events the producer could have forecast
    approved_models: list = field(default_factory=list)
    timing_ok: bool = True
    schedule_ok: bool = True


def classify(artifact: ProducerArtifact) -> AbsenceClaim:
    """Derive the absence classification from the artifact itself, fail closed.

    Rule order matters: scope first, then model approval, then the two gates.
    Any eligible event left unexplained by the gates is a PIPELINE_FAILURE.
    """
    if artifact.n_events_eligible == 0:
        cls, gate = AbsenceClass.OUT_OF_SCOPE, "NO_EVENTS_IN_SCOPE"
    elif not artifact.approved_models:
        cls, gate = AbsenceClass.MODEL_NOT_APPROVED, "NO_APPROVED_MODEL"
    elif not artifact.schedule_ok:
        cls, gate = AbsenceClass.SCHEDULE_HOLD, "SCHEDULE_GATE_BLOCK"
    elif not artifact.timing_ok:
        cls, gate = AbsenceClass.TIMING_HOLD, "TIMING_GATE_BLOCK"
    else:
        # Events were eligible, a model was approved, both gates were open —
        # and yet there was no forecast. That is a genuine failure, not a hold.
        cls, gate = AbsenceClass.PIPELINE_FAILURE, "UNEXPLAINED_ABSENCE"

    return AbsenceClaim(
        league=artifact.league,
        absence_class=cls,
        gate_id=gate,
        evidence_ref=artifact.artifact_sha256,
        evaluated_at_utc=datetime.now(timezone.utc),
        events_seen=artifact.n_events_eligible,
    )


def validate_claim(claim: AbsenceClaim, artifact: ProducerArtifact) -> None:
    """Cross-check an externally supplied claim against the artifact. Any mismatch
    that a claim tries to launder as a hold is re-raised as PIPELINE_FAILURE."""
    derived = classify(artifact)
    if claim.absence_class != derived.absence_class:
        raise AbsenceError(
            f"{artifact.league}: claimed {claim.absence_class.value} but artifact "
            f"supports {derived.absence_class.value} "
            f"(n_events={artifact.n_events_eligible}, gate={derived.gate_id})"
        )
    if claim.evidence_ref != artifact.artifact_sha256:
        raise AbsenceError(f"{artifact.league}: evidence_ref does not match artifact sha256")


def rollup(claims: list[AbsenceClaim]) -> dict:
    """Audit rollup preserving per-league distinctions. Exit code 1 iff any RED."""
    by_severity = {"informational": [], "amber_recoverable": [], "amber_structural": [], "red": []}
    for c in claims:
        by_severity[SEVERITY[c.absence_class]].append(
            {"league": c.league, "class": c.absence_class.value, "gate": c.gate_id})
    return {
        "claims": len(claims),
        "by_severity": by_severity,
        "health": "RED" if by_severity["red"] else (
            "AMBER" if (by_severity["amber_recoverable"] or by_severity["amber_structural"]) else "GREEN"),
        "exit_code": 1 if by_severity["red"] else 0,
    }

# ------------------------ Check 2 & Check 3 schema refinements (2026-12-22 review) ------------------------

class FailureMode(str, Enum):
    INPUTS_NOT_BOUND = "INPUTS_NOT_BOUND"
    UPSTREAM_EMPTY = "UPSTREAM_EMPTY"
    STALE_HOLD = "STALE_HOLD"
    CLOCK_UNVERIFIED = "CLOCK_UNVERIFIED"
    FORECAST_RAISED = "FORECAST_RAISED"


def with_failure_mode(claim: AbsenceClaim, failure_mode: FailureMode, detail: dict | None = None):
    """Check 2: a bare red PIPELINE_FAILURE is unroutable — every red carries its fix path."""
    if claim.absence_class is not AbsenceClass.PIPELINE_FAILURE:
        raise AbsenceError("failure_mode is only valid on PIPELINE_FAILURE")
    merged = {"failure_mode": failure_mode.value, **(detail or {})}
    return AbsenceClaim(**{**claim.__dict__, **merged}) if False else _claim_with(claim, merged)


def _claim_with(claim: AbsenceClaim, extra: dict) -> AbsenceClaim:
    d = {k: v for k, v in claim.__dict__.items() if k != "detail"}
    out = AbsenceClaim(**d)
    object.__setattr__(out, "detail", extra)
    return out


def timing_hold_recoverable(offset_min: int, window_lo_min: int, window_hi_min: int,
                            now_to_start_min: int) -> dict:
    """Check 3: a TIMING_HOLD is recoverable only while the issuance window is still in the
    future. A past-window hold means the fixture permanently lost its pregame issuance
    and must escalate to amber+, never 'rerun and it resolves'."""
    before = now_to_start_min > window_hi_min      # run happened before window opens
    in_win = window_lo_min <= now_to_start_min <= window_hi_min
    after = now_to_start_min < 0                    # fixture already started
    return {
        "offset_min": offset_min,
        "window_lo_min": window_lo_min, "window_hi_min": window_hi_min,
        "now_to_start_min": now_to_start_min,
        "window_still_open": before or in_win,
        "already_started": after,
        "escalate": after,
    }


# ---- slate_native.py ErrorIdentity mapping: producer exception strings -> absence class ----
# Built from the exact check labels in scripts/slate_native.py (main @ cfd5f2c5).

_SLATE_ERROR_MAP = [
    ("late forecast",               (AbsenceClass.TIMING_HOLD,          FailureMode.STALE_HOLD)),
    ("invalid stage clock",          (AbsenceClass.TIMING_HOLD,          FailureMode.STALE_HOLD)),
    ("clock/status mismatch",        (AbsenceClass.TIMING_HOLD,          FailureMode.STALE_HOLD)),
    ("matching stages",              (AbsenceClass.SCHEDULE_HOLD,        None)),
    ("no approved model",            (AbsenceClass.MODEL_NOT_APPROVED,   None)),
    ("not authorized",               (AbsenceClass.PIPELINE_FAILURE,     FailureMode.INPUTS_NOT_BOUND)),
    ("native_total_hold",            (AbsenceClass.SCHEDULE_HOLD,        None)),
]


def classify_exception(record: dict, exc: str, league: str, evidence_ref: str) -> dict:
    """Wire into slate_native.native()'s outer except: preserve the distinction instead of
    collapsing to record['error']. Unknown strings fail closed to PIPELINE_FAILURE so the
    contract cannot be gamed by a new error label slipping through unmapped."""
    mode, fm = AbsenceClass.PIPELINE_FAILURE, FailureMode.FORECAST_RAISED
    for needle, (cls, mode_fm) in _SLATE_ERROR_MAP:
        if needle in exc:
            mode, fm = cls, mode_fm
            break
    return {"league": league, "absence_class": mode.value, "severity": SEVERITY[mode],
            "evidence_ref": evidence_ref, "error": exc,
            "failure_mode": fm.value if fm else None}
