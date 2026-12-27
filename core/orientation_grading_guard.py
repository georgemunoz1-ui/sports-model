"""Offline research checks. No registration, durable writes or release authority."""
from __future__ import annotations

import hashlib
import json
import math
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone


class GuardViolationError(ValueError):
    """Contract violation with a stable reason code."""


def require(ok, code):
    if not ok:
        raise GuardViolationError(code)


def canonical_sha256(obj, exclude_keys=()):
    try:
        body = {k: v for k, v in obj.items() if k not in exclude_keys}
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, AttributeError) as exc:
        raise GuardViolationError("INVALID_PAYLOAD") from exc
    return hashlib.sha256(raw.encode()).hexdigest()


def utc(ts):
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (TypeError, ValueError, AttributeError) as exc:
        raise GuardViolationError("TIMESTAMP_PARSE") from exc
    require(dt.utcoffset() is not None, "NAIVE_TIMESTAMP")
    return dt.astimezone(timezone.utc)


def name(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def digest(value):
    return isinstance(value, str) and bool(re.fullmatch("[a-f0-9]{64}", value))


def odds(value):
    return type(value) is int and abs(value) >= 100


def verify_price_and_orientation(quote, source_receipt, *, expected_receipt_sha256=None):
    """Check spread against a receipt containing both ML prices. Pin separately for provenance."""
    actual = canonical_sha256(source_receipt, ("receipt_sha256",))
    require(actual == source_receipt.get("receipt_sha256"), "SOURCE_HASH_MISMATCH")
    if expected_receipt_sha256 is not None:
        require(actual == expected_receipt_sha256, "SOURCE_PIN_MISMATCH")
    for key in ("event_id", "home_team", "away_team", "home_line", "away_line",
                "home_price", "away_price"):
        require(key in quote and quote[key] == source_receipt.get(key),
                "PRICE_SOURCE_BINDING_MISMATCH")
    for key in ("book", "market", "captured_utc", "home_ml", "away_ml"):
        if key in quote:
            require(quote[key] == source_receipt.get(key), "PRICE_SOURCE_BINDING_MISMATCH")
    require(source_receipt.get("market", "spread") == "spread", "WRONG_MARKET")
    require(all(name(quote[k]) for k in ("event_id", "home_team", "away_team"))
            and quote["home_team"].casefold() != quote["away_team"].casefold(), "INVALID_EVENT")
    for row in (quote, source_receipt):
        for side in ("home", "away"):
            line = row[side + "_line"]
            require(type(line) in (int, float) and math.isfinite(line), "INVALID_LINE")
            require(odds(row[side + "_price"]), "INVALID_PRICE")
    h = quote["home_line"]
    require(h == -quote["away_line"], "SPREAD_NOT_MIRRORED")
    hm, am = source_receipt.get("home_ml"), source_receipt.get("away_ml")
    require(odds(hm) and odds(am), "INVALID_MONEYLINE")
    if hm == am or abs(hm) == abs(am) == 100:
        require(h == 0, "PICKEM_LINE_REQUIRED")
    else:
        require((hm < am and h < 0) or (hm > am and h > 0),
                "SPREAD_ML_ORIENTATION_MISMATCH")


def verify_forecast_seal(forecast, expected_seed, expected_draw_digest):
    actual = canonical_sha256(forecast, ("forecast_sha256",))
    require(actual == forecast.get("forecast_sha256"), "FORECAST_HASH_MISMATCH")
    require(type(expected_seed) is int and type(forecast.get("seed")) is int
            and forecast["seed"] == expected_seed >= 0, "SIM_SEED_MISMATCH")
    require(digest(expected_draw_digest) and forecast.get("draw_digest_sha256")
            == expected_draw_digest, "SIM_DIGEST_MISMATCH")


@dataclass(frozen=True)
class VerifiedEvidence:
    """Caller must obtain pins independently from trusted archives, never from submitted rows."""
    registered_utc: str
    registration_id: str
    model_id: str
    config_sha256: str
    forecast_sha256: str
    receipt_sha256: str
    seed: int
    replayed_draw_sha256: str
    final_settlement_sha256: str


def evaluate_certification_eligibility(forecast, source_receipt, settlement, approved_models,
                                       *, evidence: VerifiedEvidence | None = None, quote=None):
    """Diagnostic eligibility only. A model allowlist alone grants no certification."""
    rows = (forecast, source_receipt, settlement or {})
    for row in rows:
        require("TRAINING_ONLY" not in (row.get("lane"), row.get("artifact_label")),
                "TRAINING_ONLY_EXCLUDED")
    sealed = utc(forecast.get("sealed_utc"))
    kickoff = utc(forecast.get("kickoff_utc"))
    reasons = []
    if sealed >= kickoff:
        reasons.append("SEALED_AFTER_KICKOFF")
    if settlement is None:
        reasons.append("UNSETTLED")
    else:
        settled = utc(settlement.get("settled_utc"))
        require(settled > kickoff, "SETTLEMENT_PRECEDES_KICKOFF")
        require(settled > sealed, "SETTLEMENT_PRECEDES_SEAL")
        if settlement.get("status") != "FINAL":
            reasons.append("FINAL_REQUIRED")
    event = forecast.get("event_id")
    if not name(event) or any(row.get("event_id") != event for row in rows):
        reasons.append("EVENT_MISMATCH")
    if any(r.get("lane") != "FORWARD_LIVE" or r.get("artifact_label") is not None
           or r.get("certified_forward_eligible", True) is not True for r in rows):
        reasons.append("RESEARCH_EXPERIMENT_ONLY")
    if source_receipt.get("authenticated_provenance") is not True:
        reasons.append("UNAUTHENTICATED_PROVENANCE")
    model = forecast.get("model_id")
    if not name(model) or model not in approved_models or not digest(forecast.get("config_sha256")):
        reasons.append("UNAPPROVED_MODEL_OR_CONFIG")
    if not name(forecast.get("prospective_registration_id")):
        reasons.append("UNREGISTERED_FORECAST")
    if evidence is None:
        reasons.append("EXTERNAL_EVIDENCE_REQUIRED")
    if quote is None:
        reasons.append("QUOTE_REQUIRED")
    if reasons:
        return False, reasons
    require(utc(evidence.registered_utc) < kickoff, "LATE_REGISTRATION")
    require(evidence.registration_id == forecast["prospective_registration_id"]
            and evidence.model_id == model and evidence.config_sha256 == forecast["config_sha256"],
            "REGISTRATION_MISMATCH")
    verify_forecast_seal(forecast, evidence.seed, evidence.replayed_draw_sha256)
    require(forecast["forecast_sha256"] == evidence.forecast_sha256, "FORECAST_PIN_MISMATCH")
    require(name(source_receipt.get("book")) and source_receipt.get("market") == "spread"
            and utc(source_receipt.get("captured_utc")) < kickoff, "INVALID_CAPTURE")
    require((forecast.get("home_team"), forecast.get("away_team"))
            == (source_receipt.get("home_team"), source_receipt.get("away_team")), "TEAM_MISMATCH")
    verify_price_and_orientation(quote, source_receipt,
                                 expected_receipt_sha256=evidence.receipt_sha256)
    require(canonical_sha256(settlement) == evidence.final_settlement_sha256,
            "SETTLEMENT_PIN_MISMATCH")
    return True, []


def append_grade(ledger, grade_row, kickoff_utc):
    """Pure single-writer helper for one forecast/line per ledger, never a durable store."""
    kickoff = utc(kickoff_utc)
    settled = utc(grade_row.get("settled_utc"))
    require(settled > kickoff, "SETTLEMENT_PRECEDES_KICKOFF")
    if "sealed_utc" in grade_row:
        require(settled > utc(grade_row["sealed_utc"]), "SETTLEMENT_PRECEDES_SEAL")
    require(all(name(grade_row.get(k)) for k in ("event_id", "market", "outcome")), "INVALID_GRADE")
    def key(row):
        return row["event_id"], row["market"].casefold()
    matches = [row for row in ledger if key(row) == key(grade_row)]
    fingerprint = canonical_sha256(grade_row)
    if matches:
        require(len(matches) == 1 and canonical_sha256(matches[0]) == fingerprint,
                "DUPLICATE_GRADE_CONFLICT")
        return deepcopy(ledger)
    return deepcopy([*ledger, grade_row])
