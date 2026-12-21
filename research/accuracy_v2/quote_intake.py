"""Issue 173. Manual, single-request NBA winner pilot. No automatic API calls.

The trusted inputs are independent pins for a precommitted decision, the
retained capture receipt, and an independent actual-start record. Integrity
does not certify executability or an operator close. This module never writes
to the canonical ledger or the reviewed evidence allowlist.
"""
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlencode

from scripts import capture_cross_sport_current_odds as source

OFF = dict(action_authority=False, publication_eligible=False, official_units=0,
           market_overlay=False, selection="NO_PICK", certified_calibration_eligible=False,
           close_verified=False, clv=None)
LIMIT = "SOURCE_LIMITATION_NO_EXECUTABLE_EXPIRY_OR_OPERATOR_CLOSE"


def _check(ok, code):
    if not ok:
        raise ValueError(code)


def _stamp(raw):
    t = source.instant(raw)
    _check(t is not None, "CLOCK")
    return t


def _unique(items):
    obj = dict(items)
    _check(len(obj) == len(items), "DUPLICATE_JSON_KEY")
    return obj


def _read(path, expected):
    data = Path(path).read_bytes()
    _check(sha256(data).hexdigest() == expected, "PIN_MISMATCH")
    return json.loads(data, object_pairs_hook=_unique)


def _plan(path, pin):
    p = _read(path, pin)
    _check(p["sport"] == "NBA" and p["market"] == "h2h"
           and p["settlement"] == "FULL_GAME_INCLUDING_OVERTIME"
           and p["side"] in ("HOME", "AWAY") and p["home"] != p["away"],
           "PILOT_SCOPE")
    for key in ("rule_id", "model_id", "event_id", "provider_event_id", "bookmaker", "home", "away"):
        _check(isinstance(p[key], str) and p[key].strip() == p[key] and p[key], "IDENTITY")
    for key in ("terms_sha256", "forecast_sha256"):
        _check(re.fullmatch("[a-f0-9]{64}", p[key]), "TERMS_OR_FORECAST_PIN")
    _check(type(p["max_age_seconds"]) is int and p["max_age_seconds"] > 0
           and _stamp(p["frozen_at"]) < _stamp(p["cutoff"]) < _stamp(p["scheduled_start"]), "PLAN_CLOCK")
    return p


def acquire(plan, plan_pin, output, *, owner_free_plan=False, retention_rights=False,
            quota_ceiling=0):
    """One explicit approved free request at most, never retry on HTTP/quota failure.

    A provider cost header is only known after the response. Fail closed if
    the plan is unconfirmed or the reported usage is unavailable or unexpected.
    """
    p = _plan(plan, plan_pin)
    _check(owner_free_plan is True and retention_rights is True
           and type(quota_ceiling) is int and quota_ceiling == 1, "AUTHORITY_REQUIRED")
    _check(_stamp(p["frozen_at"]) <= source.utc() < _stamp(p["cutoff"]), "OUTSIDE_CAPTURE_WINDOW")
    receipt = source.capture("NBA", "h2h", output, free_plan_confirmed=True)
    digest = sha256((Path(output)/"receipt.json").read_bytes()).hexdigest()
    result = dict(OFF, plan_sha256=plan_pin, receipt_sha256=digest, quota=receipt["quota"],
                  request_attempts=receipt["request_attempts"], status="HOLD")
    try:
        _validate(p, receipt)
        result.update(status="REQUIRES_INDEPENDENT_READBACK")
    except ValueError as exc:
        result.update(reason=str(exc))
    with (Path(output)/"intake.json").open("x") as out:
        json.dump(result, out, allow_nan=False, sort_keys=True)
    return result


def _validate(p, r):
    _check(r["status"] in {"CAPTURED", "CAPTURED_WITH_HOLDS"} and r["http_status"] == 200,
           "ACQUISITION_FAILED")
    params = dict(regions="us", markets="h2h", oddsFormat="american", dateFormat="iso")
    url = f"https://{source.HOST}/v4/sports/{source.SPORTS['NBA']}/odds?{urlencode(params)}"
    _check(r["source_url"] == url and r["schema"] == "sports.current_odds_capture.v1"
           and r["raw_file"] == "response.bin" and r["sport"] == "NBA" and r["market"] == "h2h"
           and r["request_attempts"] == 1 and r["free_plan_attested_by_caller"] is True
           and r["close_verified"] is False and r["exact_cutoff_verified"] is False
           and r["evidence_class"] == "CURRENT_SNAPSHOT_ONLY", "SOURCE_CONTRACT")
    q = r["quota"]
    _check(all(type(q.get("x-requests-"+k)) is int for k in ("last","used","remaining"))
           and q["x-requests-last"] == 1 and q["x-requests-used"] >= 1
           and q["x-requests-remaining"] >= 0, "INVALID_QUOTA")
    _check(_stamp(p["frozen_at"]) <= _stamp(r["request_started_at"]) <= _stamp(r["retrieved_at"])
           <= _stamp(r["finished_at"]) <= _stamp(p["cutoff"]), "POST_CUTOFF")


def readback(plan, plan_pin, folder, receipt_pin, actual_start, start_pin):
    """Bind one predeclared two-way pair. No retrospective side choice."""
    result = dict(OFF, status="HOLD", scheduled=1, paired=0, plan_sha256=plan_pin,
                  receipt_sha256=receipt_pin, start_sha256=start_pin)
    try:
        p = _plan(plan, plan_pin)
        r = _read(Path(folder)/"receipt.json", receipt_pin)
        _validate(p, r)
        payload = _read(Path(folder)/"response.bin", r["response_sha256"])
        rows, holds = source.review(payload, source.SPORTS["NBA"], "h2h", _stamp(r["retrieved_at"]))
        _check(rows == r["quotes"] and holds == r["holds"]
               and len(payload) == r["supplied_event_count"], "RECEIPT_REPLAY")
        result.update(quota=r["quota"], source_holds=holds, response_sha256=r["response_sha256"])
        event = [v for v in payload if isinstance(v,dict) and v.get("id") == p["provider_event_id"]]
        _check(len(event) == 1, "EVENT_AMBIGUOUS")
        books = [b for b in event[0]["bookmakers"] if b["key"] == p["bookmaker"]]
        _check(len(books) == 1, "BOOK_AMBIGUOUS")
        markets = [m for m in books[0]["markets"] if m["key"] == "h2h"]
        _check(len(markets) == 1 and len(markets[0]["outcomes"]) == 2, "NOT_TWO_WAY")
        pair = [x for x in rows if x["provider_event_id"] == p["provider_event_id"]
                and x["bookmaker"] == p["bookmaker"]]
        _check(len(pair) == 2 and {x["side"] for x in pair} == {p["home"], p["away"]}
               and all(x["home"] == p["home"] and x["away"] == p["away"]
                       and _stamp(x["provider_scheduled_start"]) == _stamp(p["scheduled_start"])
                       and x["line"] is None for x in pair), "PAIR_IDENTITY")
        _check(all(x["update_field"] == "market.last_update" for x in pair), "BOOK_CLOCK_ONLY")
        age = (_stamp(p["cutoff"]) - _stamp(pair[0]["source_update_at"])).total_seconds()
        _check(0 <= age <= p["max_age_seconds"], "STALE")
        a = _read(actual_start, start_pin)
        _check(all(a[k] == p[k] for k in ("event_id","sport","home","away","scheduled_start"))
               and a["basis"] == "OFFICIAL_ACTUAL_START"
               and re.fullmatch("[a-f0-9]{64}",a["source_sha256"])
               and a["source_sha256"] != r["response_sha256"]
               and _stamp(p["cutoff"]) < _stamp(a["actual_start"]) <= _stamp(a["retrieved_at"]),
               "ACTUAL_START_NOT_VERIFIED")
        pair.sort(key=lambda x: x["side"] != p[p["side"].lower()])
        version = sha256(json.dumps([plan_pin, receipt_pin, pair], sort_keys=True).encode()).hexdigest()
        result.update(status="PRESTART_PROXY", reason=LIMIT, pair=pair, paired=1, quote_version=version,
                      contract=p, actual_start=a["actual_start"], update_age_seconds=age)
    except (ValueError, KeyError, TypeError, OSError, OverflowError, AttributeError) as exc:
        result["reason"] = str(exc)
    return result


def reviewed_clv(rows, paths, *, book):
    """Use the existing independent allowlist and scorer. No enrollment here."""
    from pipelines.cards.cross_sport_clv_dataset import enrich_clv_table
    return enrich_clv_table(rows, paths, book=book)
