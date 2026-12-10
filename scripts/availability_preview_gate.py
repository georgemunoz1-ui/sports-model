"""Fail-closed Gate 1/2 for the non-registerable availability preview.

Never substitute an availability-free numerical preview for a missing, stale,
malformed, or unverified player-status record. The existing primary verifier
is reused; no model fitting, inference, or live acquisition takes place here.
"""

from datetime import datetime, timedelta, timezone
import re

MAX_EVALUATION_AGE = timedelta(hours=24)
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def utc(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError("GATE_1_2_AVAILABILITY_CLOCK_INVALID")
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("GATE_1_2_AVAILABILITY_CLOCK_INVALID")
    return result.astimezone(timezone.utc)


def gate_reason(hold, cutoff):
    """Return a refusal code, not a warning; None only for checkable evidence."""
    if not isinstance(hold, dict):
        return "GATE_1_2_AVAILABILITY_MISSING"
    try:
        now = utc(cutoff)
        evaluated = utc(hold["evaluation_utc"])
    except (ValueError, KeyError, TypeError, OverflowError):
        return "GATE_1_2_AVAILABILITY_CLOCK_INVALID"
    if evaluated > now:
        return "GATE_1_2_AVAILABILITY_HOLD_FROM_FUTURE"
    if now - evaluated > MAX_EVALUATION_AGE:
        return "GATE_1_2_AVAILABILITY_STALE"
    source_hold = hold.get("source_hold")
    if source_hold is not None:
        code = source_hold.get("reason", "UNKNOWN") if isinstance(source_hold, dict) else "INVALID_HOLD"
        return "GATE_1_2_AVAILABILITY_SOURCE_HELD:" + str(code)
    ref = hold.get("team_report")
    if not isinstance(ref, dict):
        return "GATE_1_2_AVAILABILITY_MISSING"
    digest, path = ref.get("sha256"), ref.get("path")
    if not isinstance(digest, str) or not SHA256.fullmatch(digest) or path != f"availability/evidence/{digest}":
        return "GATE_1_2_AVAILABILITY_PROVENANCE_INVALID"
    return None


def require_verified_source(league, event, hold, cutoff, source_root, *, verifier=None):
    """Recheck the bound *raw* both-team reports at writer cutoff.

    models.current.availability.report_features enforces six-hour capture TTL,
    24-hour report TTL at kickoff, both-team identity and dated statuses. A
    source with an apparent fresh evaluation receipt cannot bypass those rules.
    """
    reason = gate_reason(hold, cutoff)
    if reason is not None:
        raise ValueError(reason)
    if verifier is None:
        from models.current.availability import report_features
        verifier = report_features
    packet = {"league": league, "event": event, "team_report": hold["team_report"]}
    try:
        _, observations = verifier(source_root, packet, utc(cutoff).isoformat())
    except Exception as exc:
        raise ValueError("GATE_1_2_AVAILABILITY_SOURCE_UNVERIFIED:" + type(exc).__name__ + ":" + str(exc)) from exc
    if not isinstance(observations, list) or not observations:
        raise ValueError("GATE_1_2_AVAILABILITY_MISSING_VERIFIED_OBSERVATIONS")
    return True
