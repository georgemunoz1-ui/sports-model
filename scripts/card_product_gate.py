"""Fail-closed product admission shared by the daily writer and its readback.

Resolvers are trusted *I/O adapters*, not authorities supplied by a card row.
The production adapter admits evidence only after checking native stage/run bytes.
No environment variable, CLI flag or record field enables synthetic evidence.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from collections import defaultdict
from collections.abc import Mapping

MODULE_ID = "card_product_gate"
SCHEMA_VERSION = "sports.card_product_record.v2.draft"
MANIFEST_SCHEMA = "sports.card_product_manifest.v2"
SUPPORTED_SCHEMAS = {SCHEMA_VERSION, "sports.card_product_record.v2"}
LEAGUES = {"NFL", "CFB", "CBB", "NBA", "WNBA", "NHL", "MLB", "MLS"}
MARKETS = {"MONEYLINE", "SPREAD", "TOTAL", "PUCK_LINE", "RUN_LINE", "HANDICAP", "THREE_WAY"}
PRODUCTS = {"FORECASTING", "BETTING_EVALUATION", "EXTERNAL_DIAGNOSTIC"}
STATUSES = {"AVAILABLE", "POINT_FORECAST_ONLY", "NOT_EXECUTED", "EXECUTION_FAILED", "INPUT_BLOCKED", "UNAVAILABLE"}
SPREAD_MARKETS = {"SPREAD", "PUCK_LINE", "RUN_LINE", "HANDICAP"}
REF = re.compile(r"sha256:[0-9a-f]{64}\Z")
TOLERANCE = 1e-12
NUMERIC_FORECAST_FIELDS = ("winner_probability", "simulated_winner_probability", "projected_winner_margin", "projected_total")
NUMERIC_FIELDS = set(NUMERIC_FORECAST_FIELDS) | {"reported_ev", "display_line", "display_price", "market_line", "market_price", "ev", "expected_value", "return_sd", "clv_points", "official_units", "official_stake", "decisive_count", "win", "push", "loss", "decisive_win"}
BETTING_FIELDS = {"cover_probability", "cover_prob", "ats_probability", "settlement_probability", "probabilities", "settlement", "final_score", "settled_contract_id", "settled_quote_ref", "quote", "original_quote_ref", "closing_quote", "closing_quote_ref", "clv_status", "clv_points", "ev", "expected_value", "return_sd"}
EXTERNAL_NUMERIC_FIELDS = {"reported_ev", "display_line", "display_price"}
RECORD_FIELDS = {
    "schema_version", "record_id", "league", "event_id", "model_id", "product_identity", "market", "record_kind",
    "claim_stage", "event_start_utc", "event_finality", "cohort_id", "evaluation_window_id", "contract_id",
    "qualification", "action_authority", "official_units", "official_stake", "gate_receipts",
    "winner_product_status", "margin_product_status", "total_product_status", "current_context_coverage",
    "forecast_frozen_at_utc", "input_hashes", "winner", "winner_probability", "simulated_winner_probability",
    "projected_winner_margin", "projected_total", "forecast_ref", "simulation_draws_ref", "margin_pmf_ref", "total_pmf_ref",
    "distribution_source", "denominator_key", "quote", "original_quote_ref", "settlement_law_id", "settlement_law_version",
    "settlement_law_registry_ref", "probabilities", "clv_status", "final_score", "settlement", "settled_quote_ref",
    "settled_contract_id", "closing_quote", "closing_quote_ref", "clv_points", "ev", "expected_value", "return_sd",
    "external_label", "reported_ev", "display_line", "display_price", "source_ref", "native_eligible", "coverage_reason",
    "expected_slot_ref", "forecast_status", "raw_source_ref", "native_status", "home", "away", "market_status",
    "claimed_clv", "transition_request", "authority_transition", "push_excluded", "decisive_count",
}



class GateError(ValueError):
    def __init__(self, disposition, failing_step, detail):
        self.disposition = disposition
        self.failing_step = failing_step
        self.detail = detail
        super().__init__(f"{disposition}:{failing_step}:{detail}")


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def content_digest(value):
    return "sha256:" + hashlib.sha256(canonical_bytes(value)).hexdigest()


def _receipt_digest(value):
    return "sha256:" + hashlib.sha256(b"sports.card.admission.v2\0" + canonical_bytes(value)).hexdigest()


def _safe_audit(value):
    if isinstance(value, float) and not math.isfinite(value):
        return {"rejected_nonfinite": repr(value)}
    if isinstance(value, Mapping):
        return {str(k): _safe_audit(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_audit(v) for v in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    return {"rejected_type": type(value).__name__}


def _nonfinite_paths(value, path=()):
    if isinstance(value, float) and not math.isfinite(value):
        return [list(path)]
    if isinstance(value, dict):
        return [p for key, val in value.items() for p in _nonfinite_paths(val, (*path, key))]
    if isinstance(value, list):
        return [p for key, val in enumerate(value) for p in _nonfinite_paths(val, (*path, key))]
    return []


def _restore_audit(record, paths):
    record = deepcopy(record)
    for path in paths:
        parent = record
        for key in path[:-1]:
            parent = parent[key]
        marker = parent[path[-1]]
        if not isinstance(marker, dict) or set(marker) != {"rejected_nonfinite"} or marker["rejected_nonfinite"] not in {"nan", "inf", "-inf"}:
            _fail("MANIFEST_RECEIPT_INVALID", "M3", "invalid rejected numerical audit encoding")
        parent[path[-1]] = float(marker["rejected_nonfinite"])
    return record


def _fail(status, step, detail):
    raise GateError(status, step, detail)


def instant(value):
    if not isinstance(value, str):
        raise ValueError("RFC3339 timestamp required")
    value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("timezone required")
    return value.astimezone(timezone.utc)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _same(a, b):
    if _number(a) and _number(b):
        return math.isclose(a, b, abs_tol=TOLERANCE, rel_tol=0)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


class EvidenceResolver:
    """Content-addressed evidence admitted at a verified external I/O boundary.

    Passing an object dictionary alone trusts nothing. The caller must separately
    establish trusted_refs from actual producer/source verification. Production
    does not expose allow_fixture through input files, environment or CLI.
    """
    def __init__(self, objects, *, trusted_refs=(), allowed_registry_refs=(), allow_fixture=False):
        self._objects = deepcopy(dict(objects))
        self._trusted_refs = frozenset(trusted_refs)
        self.allowed_registry_refs = frozenset(allowed_registry_refs)
        self.allow_fixture = allow_fixture is True

    def resolve(self, ref, kind=None):
        if not isinstance(ref, str) or not REF.fullmatch(ref) or ref not in self._trusted_refs:
            raise ValueError("untrusted or absent evidence reference")
        obj = self._objects.get(ref)
        if not isinstance(obj, dict) or content_digest(obj) != ref:
            raise ValueError("evidence content hash mismatch")
        if obj.get("fixture_only") is True and not self.allow_fixture:
            raise ValueError("synthetic evidence is not production evidence")
        if kind is not None and obj.get("kind") != kind:
            raise ValueError("evidence kind mismatch")
        return deepcopy(obj)


def _resolve(resolver, ref, kind=None):
    try:
        return resolver.resolve(ref, kind)
    except (ValueError, TypeError, KeyError):
        return None


def denominator_key(row):
    return [row.get(k) for k in ("product_identity", "market", "model_id", "cohort_id", "evaluation_window_id")]


def _slot_key(slot):
    key = slot.get("denominator_key") or denominator_key(slot)
    return (slot.get("event_id"), *key)


def logical_key(row):
    return (_slot_key(row), row.get("contract_id"))


def _structure(row):
    if not isinstance(row, dict):
        _fail("REJECT_BAD_TYPE", "D1", "record must be an object")
    if not isinstance(row.get("schema_version"), str) or row.get("schema_version") not in SUPPORTED_SCHEMAS:
        _fail("REJECT_SCHEMA_VERSION", "D1", "unsupported schema_version")
    for key in ("record_id", "event_id", "model_id", "cohort_id", "evaluation_window_id"):
        if key not in row or row[key] is None or row[key] == "":
            _fail("REJECT_MISSING_FIELD", "D1", key)
        if not isinstance(row[key], str):
            _fail("REJECT_BAD_TYPE", "D1", key)
    enums = {"league": LEAGUES, "market": MARKETS, "record_kind": {"NUMERICAL", "COVERAGE"},
             "claim_stage": {"PREGAME", "POSTGAME"}}
    for key, values in enums.items():
        if key not in row:
            _fail("REJECT_MISSING_FIELD", "D1", key)
        if not isinstance(row[key], str) or row[key] not in values:
            _fail("REJECT_BAD_ENUM", "D1", key)
    if not isinstance(row.get("event_finality", "UNKNOWN"), str) or row.get("event_finality", "UNKNOWN") not in {"SCHEDULED", "IN_PROGRESS", "FINAL", "UNKNOWN"}:
        _fail("REJECT_BAD_ENUM", "D1", "event_finality")
    for key in ("winner_product_status", "margin_product_status", "total_product_status"):
        if key not in row:
            _fail("REJECT_MISSING_FIELD", "D1", key)
        if not isinstance(row[key], str) or row[key] not in STATUSES:
            _fail("REJECT_BAD_ENUM", "D1", key)
    if not isinstance(row.get("current_context_coverage", "UNKNOWN"), str) or row.get("current_context_coverage", "UNKNOWN") not in {"FULL", "REDUCED", "MINIMAL", "UNKNOWN"}:
        _fail("REJECT_BAD_ENUM", "D1", "current_context_coverage")
    def walk(value, name="record"):
        if isinstance(value, float) and not math.isfinite(value):
            _fail("REJECT_NONFINITE", "D1", name)
        if isinstance(value, dict):
            for key, val in value.items():
                if isinstance(val, float) and not math.isfinite(val):
                    _fail("REJECT_NONFINITE", "D1", name + "." + key)
                if key in NUMERIC_FIELDS and val is not None and not _number(val):
                    _fail("REJECT_BAD_TYPE", "D1", name + "." + key)
                walk(val, name + "." + key)
        elif isinstance(value, list):
            for idx, val in enumerate(value):
                walk(val, name + f"[{idx}]")
        elif value is not None and not isinstance(value, (str, bool, int, float)):
            _fail("REJECT_BAD_TYPE", "D1", name)
    walk(row)


def _identity(obj, row, step="D6"):
    if obj is None:
        return
    if obj.get("model_id") is not None and obj["model_id"] != row["model_id"]:
        _fail("REJECT_MODEL_ID_MISMATCH", step, "resolved evidence belongs to another model")
    if obj.get("event_id") is not None and obj["event_id"] != row["event_id"]:
        _fail("REJECT_EVENT_ID_MISMATCH", step, "resolved evidence belongs to another event")
    if obj.get("market") is not None and obj["market"] != row["market"]:
        _fail("REJECT_CONTRACT_MISMATCH", step, "resolved evidence belongs to another market")


def _law(row, resolver):
    ref = row.get("settlement_law_registry_ref")
    registry = _resolve(resolver, ref, "LAW_REGISTRY") if isinstance(ref, str) and ref in resolver.allowed_registry_refs else None
    law_id = row.get("settlement_law_id")
    law = (registry or {}).get("laws", {}).get(law_id) if isinstance(law_id, str) else None
    quote = row.get("quote") if isinstance(row.get("quote"), dict) else {}
    if (not isinstance(law, dict) or str(law.get("version")) != row.get("settlement_law_version")
            or law.get("league") != row["league"] or law.get("market") != row["market"]
            or law.get("period") != quote.get("period")
            or law.get("score_basis") != "HOME_MINUS_AWAY"
            or law.get("push") != "adjusted_margin_zero"
            or row["league"] != "NFL" or row["market"] != "SPREAD"
            or type(law.get("includes_overtime")) is not bool
            or law["includes_overtime"] != (quote.get("settlement_scope") == "INCLUDING_OT")):
        _fail("UNSUPPORTED_MARKET", "D5", "no approved compatible settlement law")
    if law.get("fixture_only") is True and not resolver.allow_fixture:
        _fail("UNSUPPORTED_MARKET", "D5", "fixture law cannot settle production claims")
    return law


def _quote_checks(row, resolver):
    quote = row.get("quote")
    if not isinstance(quote, dict):
        return  # Receipt gate reports missing authentic quote.
    if quote.get("event_id") != row["event_id"] or quote.get("market") != row["market"]:
        _fail("REJECT_CONTRACT_MISMATCH", "D6", "quote event or market mismatch")
    if content_digest(quote) != row.get("contract_id"):
        _fail("REJECT_CONTRACT_MISMATCH", "D6", "original quote does not bind contract_id")
    if row.get("settlement") is not None:
        if row.get("settled_quote_ref") != row.get("original_quote_ref") or row.get("settled_contract_id") != row.get("contract_id"):
            _fail("REJECT_CONTRACT_MISMATCH", "D6", "settlement substituted the original contract")
    original = _resolve(resolver, row.get("original_quote_ref"), "QUOTE")
    if original is not None:
        payload = {k: v for k, v in original.items() if k not in {"kind", "fixture_only"}}
        if not _same(payload, quote):
            _fail("REJECT_CONTRACT_MISMATCH", "D6", "quote fields differ from immutable original evidence")


def _temporal(row):
    if row["product_identity"] == "EXTERNAL_DIAGNOSTIC" or row["record_kind"] == "COVERAGE":
        return
    try:
        freeze, start = instant(row.get("forecast_frozen_at_utc")), instant(row.get("event_start_utc"))
    except (TypeError, ValueError):
        _fail("REJECT_GATE_UNVERIFIED", "D4", "missing or invalid native forecast clocks")
    if freeze >= start:
        _fail("REJECT_FORECAST_AFTER_START", "D7", "original native freeze is not before start")
    if row.get("settlement") is not None and row.get("event_finality") != "FINAL":
        _fail("REJECT_LIVE_AS_FINAL", "D7", "realized settlement requires FINAL")
    quote = row.get("quote")
    if isinstance(quote, dict):
        try:
            observed = instant(quote.get("quote_observed_at_utc"))
        except (TypeError, ValueError):
            _fail("REJECT_GATE_UNVERIFIED", "D4", "invalid original quote clock")
        if observed >= start:
            _fail("REJECT_QUOTE_AFTER_START", "D7", "original quote is not pregame")


def _probabilities(row, pmf):
    if not isinstance(pmf, dict) or pmf.get("kind") != "NATIVE_MARGIN_PMF" or pmf.get("margin_convention") != "HOME_MINUS_AWAY":
        _fail("DISTRIBUTION_UNVERIFIED", "D8", "verified integer margin PMF required")
    counts = pmf.get("counts")
    n = pmf.get("draw_count")
    if not isinstance(counts, dict) or not counts or type(n) is not int or n <= 0:
        _fail("DISTRIBUTION_UNVERIFIED", "D8", "invalid PMF support/count")
    parsed = {}
    for value, count in counts.items():
        try:
            support = int(value)
        except (ValueError, TypeError):
            _fail("DISTRIBUTION_UNVERIFIED", "D8", "noninteger NFL margin support")
        if str(support) != value or type(count) is not int or count < 0 or support in parsed:
            _fail("DISTRIBUTION_UNVERIFIED", "D8", "invalid PMF mass")
        parsed[support] = count
    if sum(parsed.values()) != n:
        _fail("DISTRIBUTION_UNVERIFIED", "D8", "PMF counts do not reconcile")
    quote = row.get("quote") or {}
    line, side, price = quote.get("market_line"), quote.get("side"), quote.get("market_price")
    if not _number(line) or line * 2 != int(line * 2) or side not in {"HOME", "AWAY"}:
        _fail("REJECT_SETTLEMENT_MATH", "D8", "only declared integer/half-point spread contracts supported")
    if type(price) is not int or abs(price) < 100:
        _fail("REJECT_SETTLEMENT_MATH", "D8", "valid American price required")
    w = p = l = 0
    for margin, count in parsed.items():
        adjusted = (margin if side == "HOME" else -margin) + line
        if adjusted > 0:
            w += count
        elif adjusted == 0:
            p += count
        else:
            l += count
    probs = {"win": w / n, "push": p / n, "loss": l / n,
             "decisive_win": w / (w + l) if w + l else None}
    supplied = row.get("probabilities")
    if not isinstance(supplied, dict) or not _same(supplied, probs):
        _fail("REJECT_SETTLEMENT_MATH", "D8", "exact-line W/P/L or decisive probability mismatch")
    profit = price / 100 if price > 0 else 100 / abs(price)
    ev = probs["win"] * profit - probs["loss"]
    sd = math.sqrt(max(0, probs["win"] * profit ** 2 + probs["loss"] - ev ** 2))
    for key, value in (("ev", ev), ("expected_value", ev), ("return_sd", sd)):
        if row.get(key) is not None and not _same(row[key], value):
            _fail("REJECT_SETTLEMENT_MATH", "D8", key + " disagrees with full payoff law")
    if row.get("settlement") is not None:
        score = row.get("final_score") or {}
        if set(score) != {"home", "away"} or any(type(v) is not int or v < 0 for v in score.values()):
            _fail("REJECT_SETTLEMENT_MATH", "D8", "verified integer final score required")
        margin = score["home"] - score["away"]
        adjusted = (margin if side == "HOME" else -margin) + line
        settlement = "WIN" if adjusted > 0 else "LOSS" if adjusted < 0 else "PUSH"
        if row["settlement"] != settlement:
            _fail("REJECT_SETTLEMENT_MATH", "D8", "outcome disagrees with original line")
    return probs


def _null_and_math(row, resolver):
    for head, field, numeric in (("margin", "margin_pmf_ref", "projected_winner_margin"), ("total", "total_pmf_ref", "projected_total")):
        status = row.get(head + "_product_status")
        if status != "AVAILABLE" and row.get(field) is not None:
            _fail("REJECT_FABRICATED_SETTLEMENT", "D8", head + " distribution was not executed")
        if status not in {"AVAILABLE", "POINT_FORECAST_ONLY"} and row.get(numeric) is not None:
            _fail("REJECT_FABRICATED_SETTLEMENT", "D8", head + " numeric output without executed product")
    if row["product_identity"] == "EXTERNAL_DIAGNOSTIC" or row["record_kind"] == "COVERAGE":
        return
    if row["product_identity"] == "BETTING_EVALUATION":
        if row.get("margin_product_status") != "AVAILABLE" or not row.get("margin_pmf_ref"):
            _fail("REJECT_FABRICATED_SETTLEMENT", "D8", "cover claim requires executed margin distribution")
        source = row.get("distribution_source")
        if isinstance(source, str) and ("ILLUSTRATIVE" in source or "GAUSSIAN" in source):
            _fail("QUARANTINE_ILLUSTRATIVE", "D8", "illustration is not fitted native evidence")
        pmf = _resolve(resolver, row["margin_pmf_ref"])
        allowed = {"FITTED_NATIVE"} | ({"FITTED_NATIVE_FIXTURE"} if resolver.allow_fixture else set())
        if not isinstance(source, str) or source not in allowed or not pmf or pmf.get("distribution_source") != source:
            _fail("DISTRIBUTION_UNVERIFIED", "D8", "unverified fitted distribution")
        _probabilities(row, pmf)
    else:
        if row["market"] in {"MONEYLINE", "THREE_WAY"}:
            p = row.get("winner_probability")
            if row.get("winner_product_status") != "AVAILABLE" or not _number(p) or not 0 <= p <= 1:
                _fail("REJECT_PRODUCT_SHAPE", "D8", "winner head has no valid native probability")
        if row["market"] in SPREAD_MARKETS and row.get("margin_product_status") not in {"AVAILABLE", "POINT_FORECAST_ONLY"}:
            _fail("REJECT_PRODUCT_SHAPE", "D8", "unexecuted margin belongs in coverage, not numeric records")
        if row["market"] == "TOTAL" and row.get("total_product_status") not in {"AVAILABLE", "POINT_FORECAST_ONLY"}:
            _fail("REJECT_PRODUCT_SHAPE", "D8", "unexecuted total belongs in coverage, not numeric records")
        if row["market"] in SPREAD_MARKETS and row.get("margin_product_status") == "POINT_FORECAST_ONLY" and not _number(row.get("projected_winner_margin")):
            _fail("REJECT_PRODUCT_SHAPE", "D8", "mean-only margin requires a numeric native point")
        if row["market"] == "TOTAL" and row.get("total_product_status") == "POINT_FORECAST_ONLY" and not _number(row.get("projected_total")):
            _fail("REJECT_PRODUCT_SHAPE", "D8", "mean-only total requires a numeric native point")
        for head, ref in (("margin", "margin_pmf_ref"), ("total", "total_pmf_ref")):
            if row.get(head + "_product_status") == "AVAILABLE" and not _resolve(resolver, row.get(ref)):
                _fail("DISTRIBUTION_UNVERIFIED", "D8", head + " requires resolved distribution")
        for key in ("winner_probability", "simulated_winner_probability"):
            if row.get(key) is not None and not 0 <= row[key] <= 1:
                _fail("REJECT_PRODUCT_SHAPE", "D8", "probability outside [0,1]")


def _get_gate(row, resolver, name):
    receipts = row.get("gate_receipts")
    if not isinstance(receipts, dict):
        raise ValueError("gate_receipts must be an object")
    receipt = receipts.get(name)
    if not isinstance(receipt, dict) or receipt.get("status") != "PASS":
        raise ValueError(name + " receipt missing or failed")
    instant(receipt.get("at_utc"))
    evidence = resolver.resolve(receipt.get("evidence_digest"), name)
    return receipt, evidence


def _bind(evidence, required):
    if any(not _same(evidence.get(k), value) for k, value in required.items()):
        raise ValueError("receipt scope or value mismatch")


def _verify_gates(row, resolver):
    try:
        if row["record_kind"] == "COVERAGE":
            slot = resolver.resolve(row.get("expected_slot_ref"), "EXPECTED_SLOT")
            _bind(slot, {k: row[k] for k in ("event_id", "market", "model_id", "cohort_id", "evaluation_window_id")})
            if "product_identity" in slot or not resolver.allow_fixture:
                _bind(slot, {"product_identity": row["product_identity"]})
            if not resolver.allow_fixture:
                raw = resolver.resolve(row.get("raw_source_ref"), "NATIVE_ROW")
                _bind(raw, {"event_id": row["event_id"], "model_id": row["model_id"], "stage_ref": slot.get("stage_ref")})
            return
        if row["product_identity"] == "EXTERNAL_DIAGNOSTIC":
            observed = resolver.resolve(row.get("source_ref"))
            if not resolver.allow_fixture:
                _bind(observed, {k: row[k] for k in ("event_id", "model_id", "market")})
                for key in EXTERNAL_NUMERIC_FIELDS:
                    if row.get(key) is not None and not _same(observed.get(key), row[key]):
                        raise ValueError("external numerical claim differs from attributed source: " + key)
            return
        rec, h1 = _get_gate(row, resolver, "H1")
        dist = row.get("total_pmf_ref") if row["market"] == "TOTAL" else row.get("margin_pmf_ref")
        _bind(h1, {k: row[k] for k in ("event_id", "market", "model_id", "event_start_utc", "forecast_frozen_at_utc", "forecast_ref", "input_hashes")})
        _bind(h1, {"distribution_ref": dist})
        freeze, start = instant(row["forecast_frozen_at_utc"]), instant(row["event_start_utc"])
        if instant(rec["at_utc"]) >= start or instant(rec["at_utc"]) < freeze:
            raise ValueError("original H1 writer clock is not pregame")
        if h1.get("writer_at_utc") is not None and not freeze <= instant(h1["writer_at_utc"]) < start:
            raise ValueError("actual native writer clock is not pregame")
        inputs = row.get("input_hashes")
        if not isinstance(inputs, list) or not inputs:
            raise ValueError("native inputs required")
        for ref in inputs:
            obj = resolver.resolve(ref, "INPUTS")
            _bind(obj, {"model_id": row["model_id"], "event_id": row["event_id"]})
            if instant(obj.get("cutoff_utc")) > freeze:
                raise ValueError("input cutoff after freeze")
        forecast = resolver.resolve(row["forecast_ref"], "FORECAST")
        _bind(forecast, {"event_id": row["event_id"], "model_id": row["model_id"]})
        if not resolver.allow_fixture:
            raw = resolver.resolve(row.get("raw_source_ref"), "NATIVE_ROW")
            _bind(raw, {"event_id": row["event_id"], "model_id": row["model_id"], "stage_ref": h1.get("stage_ref")})
            _bind(forecast, {"raw_row_ref": row["raw_source_ref"], "stage_ref": h1.get("stage_ref")})
            for ref in inputs:
                _bind(resolver.resolve(ref, "INPUTS"), {"raw_row_ref": row["raw_source_ref"], "stage_ref": h1.get("stage_ref")})
        if row.get("winner") is not None and (not resolver.allow_fixture or "winner" in forecast) and forecast.get("winner") != row["winner"]:
            raise ValueError("winner identity does not match native forecast")
        for key in ("home", "away"):
            if row.get(key) is not None and key in forecast and forecast[key] != row[key]:
                raise ValueError("team identity does not match native forecast")
        for key in NUMERIC_FORECAST_FIELDS:
            if row.get(key) is not None and not _same(forecast.get(key), row[key]):
                raise ValueError("forecast numerical value does not match native evidence: " + key)
        if row.get("simulated_winner_probability") is not None:
            draws = resolver.resolve(row.get("simulation_draws_ref"), "SIMULATED_WINNER_COUNTS")
            _bind(draws, {"event_id": row["event_id"], "model_id": row["model_id"]})
            if not resolver.allow_fixture:
                _bind(draws, {"stage_ref": h1.get("stage_ref")})
            n, wins = draws.get("draw_count"), draws.get("wins")
            if type(n) is not int or n <= 0 or type(wins) is not int or not 0 <= wins <= n or not _same(wins / n, row["simulated_winner_probability"]):
                raise ValueError("simulation count/value binding")
        if row["product_identity"] != "BETTING_EVALUATION":
            return
        quote = resolver.resolve(row.get("original_quote_ref"), "QUOTE")
        if quote.get("quote_status") != "AUTHENTIC_EXACT" or quote.get("quote_vintage") not in {"OPENING", "MIDWEEK", "PRE_CLOSE", "CLOSING"} or not quote.get("provider_quote_id") or not quote.get("quote_source"):
            raise ValueError("NO_AUTHENTIC_LINE")
        r2, h2 = _get_gate(row, resolver, "H2")
        _bind(h2, {"event_id": row["event_id"], "contract_id": row["contract_id"], "quote_ref": row["original_quote_ref"]})
        if instant(r2["at_utc"]) < instant(quote["quote_observed_at_utc"]):
            raise ValueError("H2 predates quote")
        _, h3 = _get_gate(row, resolver, "H3")
        _bind(h3, {"event_id": row["event_id"], "model_id": row["model_id"], "contract_id": row["contract_id"], "distribution_ref": dist,
                   "settlement_law_id": row["settlement_law_id"], "probabilities": row["probabilities"]})
        _, h4 = _get_gate(row, resolver, "H4")
        _bind(h4, {"contract_id": row["contract_id"], "action_authority": "OFF", "qualification": "NO_PICK", "research_only": True})
        if row.get("settlement") is not None:
            r5, h5 = _get_gate(row, resolver, "H5_FINAL")
            _bind(h5, {"event_id": row["event_id"], "contract_id": row["contract_id"], "event_finality": "FINAL", "final_score": row["final_score"], "settlement": row["settlement"], "original_quote_ref": row["original_quote_ref"]})
            if instant(r5["at_utc"]) <= start:
                raise ValueError("final evidence before game")
    except (ValueError, TypeError, KeyError) as exc:
        _fail("REJECT_GATE_UNVERIFIED", "D4", str(exc))


def _closing(row, resolver):
    """Optional closing evidence cannot invalidate an independently valid grade."""
    if row["product_identity"] != "BETTING_EVALUATION":
        return [], None
    quote, close = row.get("quote") or {}, row.get("closing_quote")
    pending = row.get("event_finality") == "SCHEDULED" and close is None and not row.get("closing_quote_ref")
    status = "CLV_PENDING" if pending else "CLV_UNVERIFIED"
    try:
        if not isinstance(close, dict):
            raise ValueError("close absent")
        proof = resolver.resolve(row.get("closing_quote_ref"), "QUOTE")
        payload = {k: v for k, v in proof.items() if k not in {"kind", "fixture_only"}}
        if not _same(payload, close):
            raise ValueError("closing payload differs from evidence")
        for key in ("event_id", "market", "period", "settlement_scope", "side", "quote_source"):
            if close.get(key) != quote.get(key):
                raise ValueError("closing contract not comparable")
        if close.get("quote_vintage") != "CLOSING" or close.get("quote_status") != "AUTHENTIC_EXACT" or not close.get("provider_quote_id"):
            raise ValueError("closing quote not authentic")
        t = instant(close.get("quote_observed_at_utc"))
        if not (instant(row["forecast_frozen_at_utc"]) < t < instant(row["event_start_utc"])) or t < instant(quote["quote_observed_at_utc"]):
            raise ValueError("closing timestamp invalid")
        if type(close.get("market_price")) is not int or abs(close["market_price"]) < 100 or not _number(close.get("market_line")):
            raise ValueError("closing price/line invalid")
        receipt, h5 = _get_gate(row, resolver, "H5_CLOSE")
        _bind(h5, {"contract_id": row["contract_id"], "original_quote_ref": row["original_quote_ref"], "closing_quote_ref": row["closing_quote_ref"], "same_book_and_settlement": True})
        if instant(receipt["at_utc"]) < t:
            raise ValueError("close receipt precedes observation")
        points = quote["market_line"] - close["market_line"]
        if row.get("clv_points") is not None and not _same(row["clv_points"], points):
            raise ValueError("CLV points mismatch")
        row["clv_points"] = points
        row["clv_status"] = "CLV_VERIFIED"
        return [], "CLV_VERIFIED"
    except (ValueError, TypeError, KeyError):
        row["clv_status"] = status
        row.pop("clv_points", None)
        # Invalid candidate quote remains in immutable input audit only.
        row.pop("closing_quote", None)
        row.pop("closing_quote_ref", None)
        return [status], status


def admission_receipt(row):
    return _receipt_digest({"schema": "sports.card_admission_receipt.v2", "record": {k: v for k, v in row.items() if k != "admission_receipt_digest"}})


def admit_record(candidate, resolver, context=None):
    context = context or {}
    raw = deepcopy(candidate)
    audit = _safe_audit(raw)
    raw_digest = content_digest(audit)
    try:
        _structure(raw)
        row = deepcopy(raw)
        product, kind = row.get("product_identity"), row["record_kind"]
        if not isinstance(product, str) or product not in PRODUCTS:
            _fail("QUARANTINE_UNKNOWN_PRODUCT", "D2", "explicit recognized product_identity required")
        if set(row) - RECORD_FIELDS:
            _fail("REJECT_PRODUCT_SHAPE", "D3", "unknown numerical/product fields: " + ",".join(sorted(set(row) - RECORD_FIELDS)))
        if product == "FORECASTING" and any(row.get(k) is not None for k in BETTING_FIELDS | EXTERNAL_NUMERIC_FIELDS):
            _fail("REJECT_PRODUCT_SHAPE", "D3", "forecasting record contains betting claims")
        if kind == "COVERAGE" and (any(row.get(k) is not None for k in (*NUMERIC_FORECAST_FIELDS, *BETTING_FIELDS, "reported_ev")) or row.get("forecast_frozen_at_utc") is not None):
            _fail("REJECT_PRODUCT_SHAPE", "D3", "coverage record cannot invent numeric forecast or quote")
        if product == "EXTERNAL_DIAGNOSTIC" and (row.get("external_label") != product or row.get("native_eligible") is not False or any(row.get(k) is not None for k in BETTING_FIELDS)):
            _fail("REJECT_PRODUCT_SHAPE", "D3", "external diagnostic must remain labeled and unauthenticated")
        if product == "FORECASTING" and row.get("contract_id") is not None:
            _fail("REJECT_PRODUCT_SHAPE", "D3", "forecasting record cannot claim a betting contract")
        if product == "FORECASTING" and kind == "NUMERICAL":
            shape_market = "SPREAD" if row["market"] in SPREAD_MARKETS else "MONEYLINE" if row["market"] == "THREE_WAY" else row["market"]
            foreign = {"MONEYLINE": ("projected_winner_margin", "projected_total"), "SPREAD": ("winner_probability", "simulated_winner_probability", "projected_total"), "TOTAL": ("winner_probability", "simulated_winner_probability", "projected_winner_margin")}.get(shape_market, ())
            if any(row.get(k) is not None for k in foreign):
                _fail("REJECT_PRODUCT_SHAPE", "D3", "separate model/market outputs require separate records")
        if product == "BETTING_EVALUATION" and kind == "NUMERICAL":
            _law(row, resolver)
        for ref in (row.get("forecast_ref"), row.get("margin_pmf_ref"), row.get("total_pmf_ref"), row.get("simulation_draws_ref")):
            _identity(_resolve(resolver, ref), row)
        if product == "BETTING_EVALUATION":
            _quote_checks(row, resolver)
        _temporal(row)
        _null_and_math(row, resolver)
        if row.get("action_authority") != "OFF" or row.get("qualification") != "NO_PICK" or row.get("official_units", 0) != 0 or row.get("official_stake", 0) != 0 or row.get("authority_transition") or row.get("transition_request"):
            _fail("REJECT_AUTHORITY_TRANSITION", "D10", "P0-A never authorizes action")
        _verify_gates(row, resolver)
        key = denominator_key(row)
        if row.get("denominator_key") is not None and row["denominator_key"] != key:
            _fail("EXCLUDE_CONTAMINATED", "D9", "caller denominator differs from derived identity")
        approved = context.get("approved_cohorts")
        if approved is not None and (row["cohort_id"], row["evaluation_window_id"]) not in {tuple(x) for x in approved}:
            _fail("EXCLUDE_CONTAMINATED", "D9", "cohort/window not independently admitted")
        slots = context.get("expected_slots")
        if slots is not None:
            matching_slots = [s for s in slots if _slot_key(s) == _slot_key(row)]
            if not matching_slots or not any("contract_id" not in s or s["contract_id"] == row.get("contract_id") for s in matching_slots):
                _fail("EXCLUDE_CONTAMINATED", "D9", "record outside independently expected population/contract")
        if approved is None and slots is None:
            _fail("EXCLUDE_CONTAMINATED", "D9", "no independent cohort/window evidence")
        if row.get("push_excluded") is False or (row.get("decisive_count") is not None and row["decisive_count"] != int(row.get("settlement") in {"WIN", "LOSS"})):
            _fail("EXCLUDE_CONTAMINATED", "D9", "decisive count or push policy invalid")
        caveats, clv_status = _closing(row, resolver)
        row["denominator_key"] = key
        row["caveats"] = caveats
        row["admission_status"] = "ADMITTED_WITH_CAVEAT" if caveats else "ADMITTED"
        row["metric_eligibility"] = {
            "forecast": product == "FORECASTING" and kind == "NUMERICAL",
            "authenticated_comparison": product == "BETTING_EVALUATION" and kind == "NUMERICAL",
            "realized": product == "BETTING_EVALUATION" and row.get("settlement") is not None,
            "decisive": product == "BETTING_EVALUATION" and row.get("settlement") in {"WIN", "LOSS"},
            "clv": product == "BETTING_EVALUATION" and clv_status == "CLV_VERIFIED",
            "external": product == "EXTERNAL_DIAGNOSTIC",
        }
        row["source_provenance"] = deepcopy(context.get("source_provenance", {}))
        row["raw_record_digest"] = raw_digest
        row["admission_receipt_digest"] = admission_receipt(row)
        return {"disposition": row["admission_status"], "route": "coverage" if kind == "COVERAGE" else "records", "record": row,
                "record_id": row["record_id"], "raw_record_digest": raw_digest, "input_record": audit,
                "admission_receipt_digest": row["admission_receipt_digest"]}
    except GateError as exc:
        return {"disposition": exc.disposition, "failing_step": exc.failing_step, "detail": exc.detail,
                "route": "rejected", "record_id": audit.get("record_id") if isinstance(audit, dict) else None,
                "raw_record_digest": raw_digest, "input_record": audit, "nonfinite_paths": _nonfinite_paths(raw), "action_authority": "OFF"}


def derive_metrics(decisions, expected_slots=None):
    rows = [d["record"] for d in decisions if d["route"] != "rejected"]
    numerical = [r for r in rows if r["record_kind"] == "NUMERICAL"]
    forecast = [r for r in numerical if r["product_identity"] == "FORECASTING"]
    betting = [r for r in numerical if r["product_identity"] == "BETTING_EVALUATION"]
    spread = [r for r in betting if r["market"] in SPREAD_MARKETS]
    available = {_slot_key(r) for r in numerical if r["product_identity"] != "EXTERNAL_DIAGNOSTIC"}
    expected = {_slot_key(s) for s in expected_slots} if expected_slots is not None else None
    spread_expected = {k for k in expected or () if k[2] in SPREAD_MARKETS and k[1] == "FORECASTING"}
    forecast_expected = {k for k in expected or () if k[1] == "FORECASTING"}
    betting_expected = {k for k in expected or () if k[1] == "BETTING_EVALUATION"}
    forecast_available = {_slot_key(r) for r in forecast}
    betting_available = {_slot_key(r) for r in betting}
    # No declared slots for a product is unknown scope, never evidence of 0/0
    # completeness. The forecasting census cannot establish a betting census.
    def board_status(population, observed):
        if not population:
            return "PARTIAL" if observed else "NOT_EVALUATED"
        return "COMPLETE" if population <= observed else "PARTIAL"
    forecasting_status = board_status(forecast_expected, forecast_available)
    betting_status = board_status(betting_expected, betting_available)
    distribution_available = {_slot_key(r) for r in forecast
        if (r["market"] in {"MONEYLINE", "THREE_WAY"} and r.get("winner_probability") is not None)
        or (r["market"] in SPREAD_MARKETS and r.get("margin_product_status") == "AVAILABLE" and r.get("margin_pmf_ref"))
        or (r["market"] == "TOTAL" and r.get("total_product_status") == "AVAILABLE" and r.get("total_pmf_ref"))}
    metrics = {
        "numeric_winner_count": sum(r["market"] in {"MONEYLINE", "THREE_WAY"} and r.get("winner_probability") is not None for r in forecast),
        "native_spread_count": len(spread),
        "spread_point_count": sum(r["market"] in SPREAD_MARKETS and r.get("projected_winner_margin") is not None for r in forecast),
        "native_betting_count": len(betting), "pregame_comparison_count": len(betting),
        "realized_count": sum(r["metric_eligibility"]["realized"] for r in betting),
        "clv_count": sum(r["metric_eligibility"]["clv"] for r in betting),
        "win_count": sum(r.get("settlement") == "WIN" for r in betting),
        "push_count": sum(r.get("settlement") == "PUSH" for r in betting),
        "loss_count": sum(r.get("settlement") == "LOSS" for r in betting),
        "decisive_count": sum(r["metric_eligibility"]["decisive"] for r in betting),
        "spread_expected": len(spread_expected) if expected is not None else None,
        "spread_available": len(spread_expected & available),
        "expected_slot_count": len(expected) if expected is not None else None,
        "available_slot_count": len((expected or set()) & available),
        "forecasting_status": forecasting_status,
        "betting_status": betting_status,
        "forecasting_expected_slot_count": len(forecast_expected) if forecast_expected else None,
        "betting_expected_slot_count": len(betting_expected) if betting_expected else None,
        "forecasting_available_slot_count": len(forecast_available),
        "betting_available_slot_count": len(betting_available),
        "forecasting_distribution_available_slot_count": len(distribution_available),
        "forecasting_point_only_count": sum(r.get("margin_product_status") == "POINT_FORECAST_ONLY" or r.get("total_product_status") == "POINT_FORECAST_ONLY" for r in forecast),
        "card_status": "COMPLETE" if forecasting_status == betting_status == "COMPLETE" and not any(d["route"] == "rejected" for d in decisions) else "PARTIAL",
        "action_authority": "OFF", "official_units": 0,
    }
    groups = defaultdict(lambda: {"observation_keys": [], "forecast_count": 0, "authenticated_comparison_count": 0,
                                  "wins": 0, "pushes": 0, "losses": 0, "clv_count": 0, "coverage_count": 0})
    for slot in expected_slots or ():
        groups[tuple(_slot_key(slot)[1:])]
    for r in rows:
        g = groups[tuple(r["denominator_key"])]
        g["observation_keys"].append([r["event_id"], r.get("contract_id")])
        e = r["metric_eligibility"]
        g["forecast_count"] += int(e["forecast"])
        g["authenticated_comparison_count"] += int(e["authenticated_comparison"])
        g["clv_count"] += int(e["clv"])
        g["coverage_count"] += int(r["record_kind"] == "COVERAGE")
        for key, outcome in (("wins", "WIN"), ("pushes", "PUSH"), ("losses", "LOSS")):
            g[key] += int(e["realized"] and r.get("settlement") == outcome)
    registry = []
    for key, value in sorted(groups.items()):
        decisive = value["wins"] + value["losses"]
        expected_count = sum(tuple(k[1:]) == key for k in expected) if expected is not None else None
        registry.append({"denominator_key": list(key), **value, "expected_count": expected_count,
                         "decisive_count": decisive, "ats_hit_rate": value["wins"] / decisive if decisive else None,
                         "push_excluded_from_decisive": True})
    metrics["denominator_registry"] = registry
    return metrics


def validate_aggregate_claim(claim, metrics):
    """Validate a requested aggregate against this writer's own admitted set."""
    if not isinstance(claim, dict):
        _fail("EXCLUDE_CONTAMINATED", "D9", "aggregate claim must be an object")
    claim = claim.get("aggregate_claim", claim)
    key = claim.get("denominator_key")
    groups = [x for x in metrics["denominator_registry"] if x["denominator_key"] == key]
    if not isinstance(key, list) or len(key) != 5 or claim.get("source_product", key[0]) != key[0] or len(groups) != 1:
        _fail("EXCLUDE_CONTAMINATED", "D9", "aggregate product/population mismatch")
    group = groups[0]
    spec = {"authenticated_comparison_coverage": ("BETTING_EVALUATION", "authenticated_comparison_count", "expected_count"),
            "forecast_coverage": ("FORECASTING", "forecast_count", "expected_count"),
            "ats_hit_rate": ("BETTING_EVALUATION", "wins", "decisive_count")}.get(claim.get("metric"))
    if not spec or key[0] != spec[0] or claim.get("numerator") != group[spec[1]] or claim.get("denominator") != group[spec[2]]:
        _fail("EXCLUDE_CONTAMINATED", "D9", "aggregate counts differ from admitted logical observations")
    return True


def _verify_provenance(provenance, resolver):
    try:
        run = resolver.resolve(provenance.get("source_run_evidence_ref"), "SOURCE_RUN")
        attempt = provenance.get("execution_attempt")
        if type(attempt) is not int or attempt < 1 or not provenance.get("execution_run_id"):
            raise ValueError("missing actual run/attempt")
        if str(run.get("run_id")) != str(provenance["execution_run_id"]) or run.get("attempt", run.get("run_attempt")) != attempt:
            raise ValueError("producer run/attempt mismatch")
        commit = provenance.get("source_commit", run.get("source_commit"))
        if not commit or commit != run.get("source_commit"):
            raise ValueError("producer commit missing or mismatched")
        if not resolver.allow_fixture and not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("invalid source commit")
        consumed = provenance.get("consumed_artifact_digests")
        if not isinstance(consumed, list) or not consumed or len(set(consumed)) != len(consumed):
            raise ValueError("no unique consumed artifact bytes")
        bound = run.get("artifact_refs", [run.get("artifact_ref")])
        if set(consumed) != set(bound):
            raise ValueError("source run does not bind consumed artifacts")
        for ref in consumed:
            resolver.resolve(ref)
        return run
    except (ValueError, TypeError, KeyError) as exc:
        _fail("NO_ELIGIBLE_RUN", "M1", str(exc))


def _manifest_digest(manifest):
    return content_digest({k: v for k, v in manifest.items() if k != "aggregate_digest"})


def build_manifest(decisions, provenance, resolver, expected_slots=None, *, generated_at_utc=None, context=None):
    _verify_provenance(provenance, resolver)
    admitted = [d for d in decisions if d["route"] != "rejected"]
    rejected = [d for d in decisions if d["route"] == "rejected"]
    metrics = derive_metrics(decisions, expected_slots)
    result = {
        "schema_version": MANIFEST_SCHEMA, "disposition": "MANIFEST_PUBLISHED", "action_authority": "OFF", "official_units": 0,
        "generated_at_utc": generated_at_utc or datetime.now(timezone.utc).isoformat(), **deepcopy(provenance),
        "record_count": len(decisions), "admitted_count": len(admitted), "rejected_count": len(rejected),
        "records": [{"record_id": d["record_id"], "admission_receipt_digest": d["admission_receipt_digest"], "record_digest": content_digest(d["record"])} for d in admitted],
        "rejected": [{k: d[k] for k in ("record_id", "disposition", "failing_step", "detail", "raw_record_digest")} for d in rejected],
        "expected_census_digest": content_digest(expected_slots) if expected_slots is not None else None,
        "settlement_law_registry_refs": sorted(resolver.allowed_registry_refs), "metrics": metrics,
    }
    result["aggregate_digest"] = _manifest_digest(result)
    verify_product_manifest(result, decisions, resolver, expected_slots, context=context)
    return result


def verify_product_manifest(manifest, decisions, resolver, expected_slots=None, *, context=None):
    run = _verify_provenance(manifest, resolver)
    if manifest.get("disposition") != "MANIFEST_PUBLISHED":
        _fail("MANIFEST_INCONSISTENT", "M2", "manifest publication state changed")
    if manifest.get("schema_version") != MANIFEST_SCHEMA or manifest.get("settlement_law_registry_refs") != sorted(resolver.allowed_registry_refs):
        _fail("MANIFEST_INCONSISTENT", "M2", "manifest schema or registry pin mismatch")
    admitted = [d for d in decisions if d["route"] != "rejected"]
    rejected = [d for d in decisions if d["route"] == "rejected"]
    counts = (manifest.get("record_count"), manifest.get("admitted_count"), manifest.get("rejected_count"))
    if any(type(n) is not int or n < 0 for n in counts) or counts != (len(decisions), len(admitted), len(rejected)) or counts[0] != counts[1] + counts[2]:
        _fail("MANIFEST_INCONSISTENT", "M2", "record/admission counts do not reconcile")
    ids = [d.get("record_id") for d in decisions]
    keys = [logical_key(d["record"]) for d in admitted]
    if len(ids) != len(set(ids)) or len(keys) != len(set(keys)):
        _fail("DUPLICATE_OBSERVATION", "M2", "duplicate record ID or logical observation")
    if manifest.get("metrics") != derive_metrics(decisions, expected_slots) or manifest.get("expected_census_digest") != (content_digest(expected_slots) if expected_slots is not None else None):
        _fail("MANIFEST_INCONSISTENT", "M2", "derived metric or census mismatch")
    entries = manifest.get("records")
    if not isinstance(entries, list) or len(entries) != len(admitted):
        _fail("MANIFEST_INCONSISTENT", "M2", "admitted entry census mismatch")
    expected_rejected = [{k: d[k] for k in ("record_id", "disposition", "failing_step", "detail", "raw_record_digest")} for d in rejected]
    if manifest.get("rejected") != expected_rejected:
        _fail("MANIFEST_RECEIPT_INVALID", "M3", "rejected audit census or reasons changed")
    ctx = deepcopy(context or {})
    if expected_slots is not None:
        ctx["expected_slots"] = expected_slots
    provenance_keys = ("execution_run_id", "execution_attempt", "source_commit", "source_run_evidence_ref", "consumed_artifact_digests", "invoking_run_id")
    for decision in decisions:
        if decision.get("raw_record_digest") != content_digest(decision.get("input_record")):
            _fail("MANIFEST_RECEIPT_INVALID", "M3", "raw admission source changed")
        if decision["route"] != "rejected":
            row = decision["record"]
            source = row.get("source_provenance", {})
            if any(source.get(k) != manifest.get(k) for k in provenance_keys):
                _fail("MANIFEST_RECEIPT_INVALID", "M3", "record borrows another producer run")
            ctx["source_provenance"] = source
            if not resolver.allow_fixture:
                try:
                    if row["record_kind"] == "COVERAGE":
                        evidence = resolver.resolve(row.get("expected_slot_ref"), "EXPECTED_SLOT")
                    elif row["product_identity"] == "EXTERNAL_DIAGNOSTIC":
                        evidence = resolver.resolve(row.get("source_ref"))
                    else:
                        evidence = _get_gate(row, resolver, "H1")[1]
                    if evidence.get("stage_ref") not in run.get("artifact_refs", [run.get("artifact_ref")]):
                        raise ValueError("record evidence is outside consumed producer artifacts")
                    stage = resolver.resolve(evidence["stage_ref"], "VERIFIED_ARTIFACT")
                    stage_receipt = stage.get("stage_receipt", stage)
                    if stage_receipt.get("stage", "").upper() != row["league"]:
                        raise ValueError("record league differs from consumed native stage")
                    if str(stage_receipt.get("run_id")) != str(manifest["execution_run_id"]) or str(stage_receipt.get("run_attempt")) != str(manifest["execution_attempt"]) or stage_receipt.get("code_sha", stage_receipt.get("source_commit")) != manifest.get("source_commit"):
                        raise ValueError("record stage producer identity mismatch")
                except (ValueError, TypeError, KeyError) as exc:
                    _fail("MANIFEST_RECEIPT_INVALID", "M3", str(exc))
        if decision.get("aggregate_published") is False:
            try:
                validate_aggregate_claim(decision["input_record"], derive_metrics(decisions, expected_slots))
            except GateError as exc:
                if (decision.get("disposition"), decision.get("failing_step"), decision.get("detail")) != (exc.disposition, exc.failing_step, exc.detail):
                    _fail("MANIFEST_RECEIPT_INVALID", "M3", "aggregate rejection changed")
                continue
            _fail("MANIFEST_RECEIPT_INVALID", "M3", "invalid aggregate rejection")
        original = _restore_audit(decision["input_record"], decision.get("nonfinite_paths", []))
        readmitted = admit_record(original, resolver, ctx)
        if readmitted.get("disposition") != decision.get("disposition") or readmitted.get("route") != decision.get("route"):
            _fail("MANIFEST_RECEIPT_INVALID", "M3", "readback does not reproduce disposition")
        if decision["route"] != "rejected" and readmitted.get("record") != decision["record"]:
            _fail("MANIFEST_RECEIPT_INVALID", "M3", "readback does not reproduce admission")
        if decision["route"] == "rejected" and any(readmitted.get(k) != decision.get(k) for k in ("failing_step", "detail")):
            _fail("MANIFEST_RECEIPT_INVALID", "M3", "readback does not reproduce rejection")
    for entry, decision in zip(entries, admitted):
        row = decision["record"]
        expected_receipt = admission_receipt(row)
        if entry.get("admission_receipt_digest") != expected_receipt or row.get("admission_receipt_digest") != expected_receipt or decision.get("admission_receipt_digest") != expected_receipt or entry.get("record_digest") != content_digest(row):
            _fail("MANIFEST_RECEIPT_INVALID", "M3", "admission receipt or record digest mismatch")
        if entry.get("record_id") != row.get("record_id"):
            _fail("MANIFEST_RECEIPT_INVALID", "M3", "record identity changed")
    if manifest.get("aggregate_digest") != _manifest_digest(manifest):
        _fail("MANIFEST_RECEIPT_INVALID", "M3", "manifest aggregate digest mismatch")
    if manifest.get("action_authority") != "OFF" or manifest.get("official_units") != 0:
        _fail("MANIFEST_RECEIPT_INVALID", "M3", "manifest authority altered")
    return True
