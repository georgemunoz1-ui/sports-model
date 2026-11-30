"""ATS quote records and frozen quote lineage (``ats_quote.v1``).

Quotes are timestamped price observations bound to an event by content hash.
A lineage freezes the evaluation quote-selection policy: opening, decision
and optional closing observations are bound into one immutable record, and
evaluation always uses the frozen decision quote. Execution prices are
permitted but logged separately via :func:`attach_execution`, which returns
a new record and never mutates the frozen lineage. Research artifacts only;
no wagering authority.
"""
from __future__ import annotations

import datetime as dt
import math

from models.common import discrete_research as D

QUOTE_SCHEMA = "ats_quote.v1"
LINEAGE_SCHEMA = "ats_lineage.v1"
EXECUTION_SCHEMA = "ats_execution.v1"


def _parse_timestamp(value, label):
    if not isinstance(value, str):
        raise ValueError(f"ATS_QUOTE_TIMESTAMP_NAIVE: {label} must be an ISO "
                         f"string, got {type(value).__name__}")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"ATS_QUOTE_TIMESTAMP_INVALID: {label}={value!r} "
                         f"is not a valid ISO timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"ATS_QUOTE_TIMESTAMP_NAIVE: {label}={value!r} "
                         f"lacks a timezone")
    return parsed.astimezone(dt.timezone.utc)


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"ATS_QUOTE_FIELD_TYPE: {label} must be a non-empty "
                         f"string")
    return value


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"ATS_QUOTE_FIELD_TYPE: {label} must be a finite "
                         f"number, got {type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"ATS_QUOTE_FIELD_TYPE: {label} must be finite")
    return float(value)


def make_quote(*, quote_id, line_home_convention, american_odds,
               observed_at_utc, source, league, event_id, expires_at_utc=None):
    """Build a sealed quote record with a terminal quote_sha256.

    ``line_home_convention`` is ALWAYS the home handicap (away +3.5 at home
    -3.5 is -3.5), independent of any selected side.
    """
    odds = _number(american_odds, "american_odds")
    if odds == 0.0:
        raise ValueError("ATS_QUOTE_ODDS_ZERO: american_odds must be nonzero")
    record = {
        "schema": QUOTE_SCHEMA,
        "quote_id": _text(quote_id, "quote_id"),
        "line_home_convention": _number(line_home_convention,
                                        "line_home_convention"),
        "american_odds": odds,
        "observed_at_utc": _parse_timestamp(observed_at_utc,
                                            "observed_at_utc").isoformat(),
        "source": _text(source, "source"),
        "league": _text(league, "league"),
        "event_id": _text(event_id, "event_id"),
        "expires_at_utc": None if expires_at_utc is None else
                          _parse_timestamp(expires_at_utc,
                                           "expires_at_utc").isoformat(),
    }
    record["quote_sha256"] = D.digest(record)
    return record


def _validate_quote_content(content):
    """Structural invariants for an unsealed quote body."""
    try:
        if content["schema"] != QUOTE_SCHEMA:
            raise ValueError(f"ATS_QUOTE_SCHEMA_VERSION: expected "
                             f"{QUOTE_SCHEMA!r}, got {content['schema']!r}")
        if _number(content["american_odds"], "american_odds") == 0.0:
            raise ValueError("ATS_QUOTE_ODDS_ZERO: american_odds must be "
                             "nonzero")
        _number(content["line_home_convention"], "line_home_convention")
        _parse_timestamp(content["observed_at_utc"], "observed_at_utc")
        if content["expires_at_utc"] is not None:
            _parse_timestamp(content["expires_at_utc"], "expires_at_utc")
        for field in ("quote_id", "source", "league", "event_id"):
            _text(content[field], field)
    except (KeyError, TypeError) as exc:
        raise ValueError("ATS_QUOTE_STRUCTURE_INVALID: quote is missing "
                         "required content") from exc


def validate_quote(quote):
    """Recompute the terminal digest; refuse tampered or resealed content."""
    if not isinstance(quote, dict):
        raise ValueError(f"ATS_QUOTE_RECORD_REQUIRED: quote must be a dict, "
                         f"got {type(quote).__name__}")
    content = dict(quote)
    sealed = content.pop("quote_sha256", None)
    if not isinstance(sealed, str) or D.digest(content) != sealed:
        raise ValueError("ATS_QUOTE_BINDING_MISMATCH: quote_sha256 does not "
                         "match the quote content")
    _validate_quote_content(content)
    return dict(quote)


def _quote_ref(quote):
    return {"quote_id": quote["quote_id"],
            "quote_sha256": quote["quote_sha256"]}


def build_lineage(*, opening, decision, closing, policy_version):
    """Freeze opening/decision/(optional) closing quotes into one lineage.

    The decision quote is the evaluation price. Chronology is checked against
    observation timestamps: opening <= decision <= closing (when present).
    """
    opening = validate_quote(opening)
    decision = validate_quote(decision)
    closing = validate_quote(closing) if closing is not None else None
    opened = _parse_timestamp(opening["observed_at_utc"],
                              "opening.observed_at_utc")
    decided = _parse_timestamp(decision["observed_at_utc"],
                               "decision.observed_at_utc")
    if opened > decided:
        raise ValueError("ATS_LINEAGE_CHRONOLOGY: decision quote observed "
                         f"{decision['observed_at_utc']!r} precedes opening "
                         f"{opening['observed_at_utc']!r}")
    if closing is not None:
        closed = _parse_timestamp(closing["observed_at_utc"],
                                  "closing.observed_at_utc")
        if decided > closed:
            raise ValueError("ATS_LINEAGE_CHRONOLOGY: closing quote observed "
                             f"{closing['observed_at_utc']!r} precedes "
                             f"decision {decision['observed_at_utc']!r}")
    record = {
        "schema": LINEAGE_SCHEMA,
        "policy_version": _text(policy_version, "policy_version"),
        "opening": _quote_ref(opening),
        "decision": _quote_ref(decision),
        "closing": _quote_ref(closing) if closing is not None else None,
    }
    record["lineage_sha256"] = D.digest(record)
    return record


def attach_execution(lineage, *, execution_quote, executed_at_utc):
    """Log an execution price as a SEPARATE record; never mutates lineage.

    The frozen lineage keeps the decision quote as the evaluation price; this
    record only binds the executed quote, its price and timestamp to the
    lineage digest.
    """
    if not isinstance(lineage, dict):
        raise ValueError(f"ATS_LINEAGE_RECORD_REQUIRED: lineage must be a "
                         f"dict, got {type(lineage).__name__}")
    content = dict(lineage)
    sealed = content.pop("lineage_sha256", None)
    if (not isinstance(sealed, str) or content.get("schema") != LINEAGE_SCHEMA
            or D.digest(content) != sealed):
        raise ValueError("ATS_LINEAGE_BINDING_MISMATCH: lineage_sha256 does "
                         "not match the lineage content")
    executed_quote = validate_quote(execution_quote)
    record = {
        "schema": EXECUTION_SCHEMA,
        "lineage_sha256": sealed,
        "execution_quote_id": executed_quote["quote_id"],
        "execution_quote_sha256": executed_quote["quote_sha256"],
        "price_american_odds": executed_quote["american_odds"],
        "line_home_convention": executed_quote["line_home_convention"],
        "executed_at_utc": _parse_timestamp(executed_at_utc,
                                            "executed_at_utc").isoformat(),
    }
    record["execution_sha256"] = D.digest(record)
    return record
