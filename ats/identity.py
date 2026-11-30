"""Immutable ATS claim identity schema (``ats_claim.v1``).

A claim binds the agent, the exact model version, the forecast distribution,
the market contract and the timestamped price into one immutable identity.
The pattern mirrors ``models.common.margin_contract``: a schema string plus a
normalized snapshot whose terminal ``claim_sha256`` is recomputed over the
canonical content. Claims are research artifacts; the hash verifies internal
consistency, never source authenticity or point-in-time availability.
Wagering authority is OFF and every claim is research_only.

Normalization: numbers are coerced to finite floats, timestamps must be
tz-aware ISO strings and are normalized to UTC, unknown keys are dropped, and
keys are emitted in schema order so the canonical form is stable under dict
insertion order.
"""
from __future__ import annotations

import datetime as dt
import math

from models.common import discrete_research as D

SCHEMA_VERSION = "ats_claim.v1"
CLAIM_TYPE = "ats"
PROBABILITY_TOLERANCE = 1e-9

_IDENTITY_FIELDS = ("claim_id", "agent_id", "model_id", "model_version",
                    "forecast_sha256", "event_id", "league")
_TIMING_FIELDS = ("scheduled_start_utc", "information_cutoff_utc",
                  "line_timestamp_utc", "committed_at_utc")
_MARKET_FIELDS = ("pick", "spread_line", "line_source", "quote_id",
                  "quote_sha256", "american_odds", "settlement_period",
                  "settlement_contract_version")
_FORECAST_FIELDS = ("p_cover", "p_push", "p_loss", "predicted_home_margin",
                    "margin_sigma", "distribution_id", "distribution_sha256")
_EVALUATION_FIELDS = ("cohort_id", "scoring_policy_version",
                      "benchmark_policy_version", "hypothetical_stake_units")
_AUTHORITY_FIELDS = ("market_overlay", "research_only", "official_units")
_SECTIONS = ("identity", "timing", "market", "forecast", "evaluation",
             "authority")
_HASH_FIELDS = {"forecast_sha256", "quote_sha256", "distribution_sha256"}
_PICKS = ("home", "away")


def _parse_timestamp(value, label):
    if not isinstance(value, str):
        raise ValueError(f"ATS_CLAIM_TIMESTAMP_NAIVE: {label} must be an ISO "
                         f"string, got {type(value).__name__}")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"ATS_CLAIM_TIMESTAMP_INVALID: {label}={value!r} "
                         f"is not a valid ISO timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"ATS_CLAIM_TIMESTAMP_NAIVE: {label}={value!r} "
                         f"lacks a timezone")
    return parsed.astimezone(dt.timezone.utc)


def _timestamp(value, label):
    return _parse_timestamp(value, label).isoformat()


def _require(section, field, label):
    if field not in section:
        raise ValueError(f"ATS_CLAIM_MISSING_FIELD: {label}.{field} is required")
    return section[field]


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"ATS_CLAIM_FIELD_TYPE: {label} must be a non-empty "
                         f"string")
    return value


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"ATS_CLAIM_FIELD_TYPE: {label} must be a finite "
                         f"number, got {type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"ATS_CLAIM_FIELD_TYPE: {label} must be finite")
    return float(value)


def _flag(value, label):
    if not isinstance(value, bool):
        raise ValueError(f"ATS_CLAIM_FIELD_TYPE: {label} must be a boolean")
    return value


def _hash(value, label):
    try:
        return D.source_hash(value)
    except ValueError as exc:
        raise ValueError(f"ATS_CLAIM_HASH_INVALID: {label} must be 64 "
                         f"lowercase hex characters") from exc


def _probability(value, label):
    p = _number(value, label)
    if not 0.0 <= p <= 1.0:
        raise ValueError(f"ATS_CLAIM_PROBABILITY: {label}={p} outside [0, 1]")
    return p


def validate_claim(claim):
    """Validate a claim and return the normalized claim (schema order, no seal).

    Raises ValueError with an ALL_CAPS code on any violation. A sealed claim
    re-validates: the top-level ``claim_sha256`` is not part of the hashed
    content and is stripped from the normalized output.
    """
    if not isinstance(claim, dict):
        raise ValueError(f"ATS_CLAIM_RECORD_REQUIRED: claim must be a dict, "
                         f"got {type(claim).__name__}")
    if "schema_version" not in claim:
        raise ValueError("ATS_CLAIM_MISSING_FIELD: schema_version is required")
    if claim["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"ATS_CLAIM_SCHEMA_VERSION: expected "
                         f"{SCHEMA_VERSION!r}, got {claim['schema_version']!r}")
    if "claim_type" not in claim:
        raise ValueError("ATS_CLAIM_MISSING_FIELD: claim_type is required")
    if claim["claim_type"] != CLAIM_TYPE:
        raise ValueError(f"ATS_CLAIM_CLAIM_TYPE: expected {CLAIM_TYPE!r}, "
                         f"got {claim['claim_type']!r}")
    sections = {}
    for name in _SECTIONS:
        if name not in claim:
            raise ValueError(f"ATS_CLAIM_MISSING_FIELD: {name} section is "
                             f"required")
        if not isinstance(claim[name], dict):
            raise ValueError(f"ATS_CLAIM_FIELD_TYPE: {name} must be a dict")
        sections[name] = claim[name]

    identity = {}
    for field in _IDENTITY_FIELDS:
        value = _require(sections["identity"], field, "identity")
        identity[field] = (_hash(value, f"identity.{field}")
                           if field in _HASH_FIELDS
                           else _text(value, f"identity.{field}"))
    timing = {field: _timestamp(_require(sections["timing"], field, "timing"),
                                f"timing.{field}")
              for field in _TIMING_FIELDS}

    market = {}
    for field in _MARKET_FIELDS:
        value = _require(sections["market"], field, "market")
        if field == "pick":
            if value not in _PICKS:
                raise ValueError(f"ATS_CLAIM_PICK_INVALID: pick must be one "
                                 f"of {_PICKS}, got {value!r}")
            market[field] = value
        elif field in {"spread_line", "american_odds"}:
            market[field] = _number(value, f"market.{field}")
        elif field in _HASH_FIELDS:
            market[field] = _hash(value, f"market.{field}")
        else:
            market[field] = _text(value, f"market.{field}")
    if market["american_odds"] == 0.0:
        raise ValueError("ATS_CLAIM_ODDS_ZERO: american_odds must be nonzero")
    line = market["spread_line"]
    if abs(line * 2 - round(line * 2)) > 1e-9:
        raise ValueError(f"ATS_CLAIM_SPREAD_INCREMENT: spread_line={line} "
                         f"is not a 0.5 increment")

    forecast = {}
    for field in _FORECAST_FIELDS:
        value = _require(sections["forecast"], field, "forecast")
        if field in {"p_cover", "p_push", "p_loss"}:
            forecast[field] = _probability(value, f"forecast.{field}")
        elif field in {"predicted_home_margin", "margin_sigma"}:
            forecast[field] = _number(value, f"forecast.{field}")
        elif field in _HASH_FIELDS:
            forecast[field] = _hash(value, f"forecast.{field}")
        else:
            forecast[field] = _text(value, f"forecast.{field}")
    total = forecast["p_cover"] + forecast["p_push"] + forecast["p_loss"]
    if abs(total - 1.0) > PROBABILITY_TOLERANCE:
        raise ValueError(f"ATS_CLAIM_PROBABILITY_SUM: p_cover + p_push + "
                         f"p_loss = {total!r}, expected 1.0")

    evaluation = {}
    for field in _EVALUATION_FIELDS:
        value = _require(sections["evaluation"], field, "evaluation")
        evaluation[field] = (_number(value, f"evaluation.{field}")
                             if field == "hypothetical_stake_units"
                             else _text(value, f"evaluation.{field}"))

    authority = {}
    for field in _AUTHORITY_FIELDS:
        value = _require(sections["authority"], field, "authority")
        authority[field] = (_flag(value, f"authority.{field}")
                            if field in {"market_overlay", "research_only"}
                            else _number(value, f"authority.{field}"))

    return {"schema_version": SCHEMA_VERSION, "claim_type": CLAIM_TYPE,
            "identity": identity, "timing": timing, "market": market,
            "forecast": forecast, "evaluation": evaluation,
            "authority": authority}


def canonical_claim(claim):
    """Normalized key ordering for hashing; excludes any seal field."""
    return validate_claim(claim)


def claim_sha256(claim):
    """Terminal self-hash over the canonical claim content."""
    return D.digest(canonical_claim(claim))


def seal_claim(claim):
    """Return the normalized claim plus a terminal top-level claim_sha256."""
    canonical = canonical_claim(claim)
    sealed = dict(canonical)
    sealed["claim_sha256"] = D.digest(canonical)
    return sealed


def identity_key(claim):
    """Duplicate-identity contract key for a claim."""
    c = validate_claim(claim)
    return (c["identity"]["event_id"], c["identity"]["agent_id"],
            c["identity"]["model_id"], c["identity"]["model_version"],
            c["market"]["pick"], c["market"]["spread_line"],
            c["market"]["settlement_period"],
            c["market"]["settlement_contract_version"])


def check_duplicate(claim, existing_keys):
    """Refuse a claim whose identity key is already present."""
    key = identity_key(claim)
    if key in set(existing_keys):
        raise ValueError(f"ATS_CLAIM_DUPLICATE_IDENTITY: identity key "
                         f"{key!r} already exists")


def check_timing(claim, *, quote=None, quote_expires_at_utc=None, now_utc):
    """Submission must follow quote observation and precede expiry/kickoff.

    ``now_utc`` is the caller-supplied evaluation reference clock; it is
    validated for timezone awareness in v1 and reserved for policy checks.
    """
    c = validate_claim(claim)
    timing = c["timing"]
    committed = _parse_timestamp(timing["committed_at_utc"],
                                 "timing.committed_at_utc")
    _parse_timestamp(now_utc, "now_utc")
    if quote is not None:
        observed = _parse_timestamp(quote["observed_at_utc"],
                                    "quote.observed_at_utc")
        if observed > committed:
            raise ValueError("ATS_CLAIM_QUOTE_AFTER_COMMITMENT: quote "
                             f"observed at {quote['observed_at_utc']!r} after "
                             f"commitment {timing['committed_at_utc']!r}")
    if quote_expires_at_utc is not None:
        expires = _parse_timestamp(quote_expires_at_utc, "quote_expires_at_utc")
        if committed >= expires:
            raise ValueError("ATS_CLAIM_QUOTE_EXPIRED: commitment "
                             f"{timing['committed_at_utc']!r} at/after quote "
                             f"expiry {quote_expires_at_utc!r}")
    if committed >= _parse_timestamp(timing["scheduled_start_utc"],
                                     "timing.scheduled_start_utc"):
        raise ValueError("ATS_CLAIM_AFTER_KICKOFF: commitment "
                         f"{timing['committed_at_utc']!r} at/after scheduled "
                         f"start {timing['scheduled_start_utc']!r}")
    if _parse_timestamp(timing["information_cutoff_utc"],
                        "timing.information_cutoff_utc") > committed:
        raise ValueError("ATS_CLAIM_CUTOFF_AFTER_COMMITMENT: information "
                         f"cutoff {timing['information_cutoff_utc']!r} after "
                         f"commitment {timing['committed_at_utc']!r}")
