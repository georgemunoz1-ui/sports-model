"""Issue 173. Read-only NBA winner pilot. No key access, requests, or enrollment.

An intake plan fixes an ordered fixture inventory, one book, a freshness limit
and a one-request budget. A separate, post-capture readback supplies the digest
of receipt.json and seal time. Neither caller input is independent evidence.
Proxy rows carry no cutoff, close, outcome, CLV or qualification authority.
The separate subset report consumes only reviewed exports via existing gates.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from scripts import capture_cross_sport_current_odds as capture

SOURCE = (f"https://{capture.HOST}/v4/sports/{capture.SPORTS['NBA']}/odds"
          "?regions=us&markets=h2h&oddsFormat=american&dateFormat=iso")


class _Hold(ValueError):
    """Safe machine-readable reason for the report."""


def _require(condition, reason):
    if not condition:
        raise _Hold(reason)


def _clock(value):
    t = capture.instant(value)
    _require(t is not None, "INVALID_CLOCK")
    return t


def _unique(items):
    result = dict(items)
    _require(len(result) == len(items), "DUPLICATE_JSON_KEY")
    return result


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _read_capture(folder, receipt_sha256, sealed_at, frozen_at, max_credits):
    receipt = (folder / "receipt.json").read_bytes()
    _require(sha256(receipt).hexdigest() == receipt_sha256, "RECEIPT_DIGEST")
    r = json.loads(receipt, object_pairs_hook=_unique)
    _require(isinstance(r, dict), "INVALID_RECEIPT")
    _canonical(r)
    _require(r.get("schema") == "sports.current_odds_capture.v1" and
             r.get("sport") == "NBA" and r.get("market") == "h2h" and
             r.get("source_url") == SOURCE and r.get("evidence_class") == "CURRENT_SNAPSHOT_ONLY"
             and r.get("exact_cutoff_verified") is False and r.get("close_verified") is False,
             "SOURCE_POLICY")
    if r.get("status") in ("THE_ODDS_API_KEY_UNCONFIGURED", "FREE_PLAN_NOT_CONFIRMED",
                           "ACQUISITION_OR_PARSE_FAILED", "CLOCK_ORDER_INVALID"):
        raise _Hold(r["status"])
    if r.get("http_status") in (403, 429):
        raise _Hold("HTTP_" + str(r["http_status"]))
    _require(r.get("status") in ("CAPTURED", "CAPTURED_WITH_HOLDS") and
             r.get("http_status") == 200 and r.get("free_plan_attested_by_caller") is True and
             type(r.get("request_attempts")) is int and r["request_attempts"] == 1,
             "ACQUISITION_HELD")
    quota = r["quota"]
    remaining, used, last = (quota["x-requests-" + k] for k in ("remaining", "used", "last"))
    _require(all(type(v) is int and v >= 0 for v in (remaining, used, last)) and
             remaining > 0 and last <= used and last <= max_credits, "QUOTA_HELD")
    start, retrieved, finish = map(_clock, (r["request_started_at"], r["retrieved_at"], r["finished_at"]))
    _require(frozen_at < start <= retrieved <= finish <= sealed_at, "CAPTURE_CLOCK_ORDER")
    _require(r["raw_file"] == "response.bin", "RAW_PATH")
    raw = (folder / "response.bin").read_bytes()
    _require(len(raw) <= capture.MAX_BYTES and sha256(raw).hexdigest() == r["response_sha256"],
             "RAW_DIGEST")
    payload = json.loads(raw, object_pairs_hook=_unique)
    _canonical(payload)
    quotes, holds = capture.review(payload, capture.SPORTS["NBA"], "h2h", retrieved)
    _require(_canonical([quotes, holds, len(payload)]) ==
             _canonical([r["quotes"], r["holds"], r["supplied_event_count"]]) and quotes and
             r["status"] == ("CAPTURED_WITH_HOLDS" if holds else "CAPTURED"), "READBACK_DISAGREEMENT")
    return r, payload


def _pair(fixture, payload, book, sealed_at, max_age_seconds, retrieved, actual_start):
    home, away = fixture["home"], fixture["away"]
    _require(home != away and fixture["settlement"] == "FULL_GAME_OT" and
             fixture["line"] is None and fixture["side"] in ("HOME", "AWAY"), "TERMS_OR_SIDE")
    p = fixture["p_home"]
    _require(type(p) in (float, int) and 0 <= p <= 1 and p != .5 and
             (p > .5) == (fixture["side"] == "HOME"), "UNFROZEN_OR_NONPREFERRED_SIDE")
    events = [e for e in payload if isinstance(e, dict) and e.get("id") == fixture["provider_event_id"]]
    _require(len(events) == 1 and (events[0]["home_team"], events[0]["away_team"]) == (home, away),
             "PROVIDER_ID_OR_ORIENTATION")
    event = events[0]
    scheduled = _clock(fixture["scheduled_start"])
    _require(_clock(event["commence_time"]) == scheduled, "SCHEDULE_MISMATCH")
    issued = _clock(fixture["issued_at"])
    _require(sealed_at < issued < min(scheduled, _clock(actual_start)), "NOT_PRE_DECISION")
    books = [b for b in event["bookmakers"] if isinstance(b, dict) and b.get("key") == book]
    _require(len(books) == 1, "BOOK_MISSING_OR_AMBIGUOUS")
    # Re-review only this book to reject malformed extra outcomes dropped by the collector.
    quotes, holds = capture.review([{**event, "bookmakers": books}], capture.SPORTS["NBA"], "h2h", retrieved)
    _require(not holds and len(quotes) == 2 and {q["side"] for q in quotes} == {home, away},
             "COMPLEMENTARY_PAIR_REQUIRED")
    q = quotes[0]
    _require(q["update_field"] == "market.last_update", "BOOK_CLOCK_ONLY")
    _require(0 < (issued - _clock(q["source_update_at"])).total_seconds() <= max_age_seconds,
             "STALE_AT_ISSUE")
    odds = {x["side"]: x["american_odds"] for x in quotes}
    return dict(status="PRESTART_PROXY", reason="SOURCE_LIMITATION", update_field=q["update_field"],
                source_update_at=q["source_update_at"], home_odds=odds[home], away_odds=odds[away],
                model_p_selected=p if fixture["side"] == "HOME" else 1-p)


def review_capture(folder, plan, *, receipt_sha256, sealed_at, actual_starts):
    """Retain every planned row on acquisition failure.

    actual_starts maps native event IDs to separately supplied retrospective
    times. Requiring them prevents accidental post-start inclusion. The times
    and hashes are consistency checks only, never independent authentication.
    """
    _require(isinstance(actual_starts, dict), "ACTUAL_START_MAP")
    fixtures = plan["fixtures"]
    _require(isinstance(fixtures, list) and fixtures and set(plan) == {
        "fixtures", "book", "frozen_at", "max_credits", "max_age_seconds"}, "PLAN_SCHEMA")
    _require(all(type(plan[k]) is int and plan[k] > 0 for k in ("max_credits", "max_age_seconds"))
             and isinstance(plan["book"], str) and plan["book"].strip(), "INVALID_PLAN_LIMITS")
    schema = {"event_id", "provider_event_id", "home", "away", "scheduled_start", "issued_at",
              "side", "line", "settlement", "p_home"}
    _require(all(type(f) is dict and set(f) == schema for f in fixtures), "FIXTURE_SCHEMA")
    for field in ("event_id", "provider_event_id", "home", "away"):
        ids = [f[field] for f in fixtures]
        _require(all(isinstance(v, str) and v.strip() == v and v for v in ids), "MISSING_ID")
        if field.endswith("id"):
            _require(len(set(ids)) == len(ids), "AMBIGUOUS_INVENTORY")
    rows = [dict(event_id=f["event_id"], provider_event_id=f["provider_event_id"],
                 home=f["home"], away=f["away"], scheduled_start=f["scheduled_start"],
                 actual_start=actual_starts.get(f["event_id"]), issued_at=f["issued_at"],
                 side=f["side"], status="HELD", clv=None, authenticated=False) for f in fixtures]
    report = dict(schema="sports.nba_quote_intake.v1", planned=len(rows), rows=rows, book=plan["book"],
                  sport="NBA", market="moneyline", terms_required="FULL_GAME_OT", line=None,
                  action_authority=False, official_units=0, pick="NO_PICK",
                  plan_sha256=sha256(_canonical(plan).encode()).hexdigest(), receipt_sha256=receipt_sha256,
                  sealed_at=sealed_at, authenticated_n=0, qualification_credit=0, policy="RED/HOLD",
                  actual_start_verified=False, close_verified=False, market_overlay=False)
    try:
        seal = _clock(sealed_at)
        r, payload = _read_capture(Path(folder), receipt_sha256, seal, _clock(plan["frozen_at"]),
                                   plan["max_credits"])
        report.update({k: r[k] for k in ("quota", "response_sha256", "request_started_at",
                                         "retrieved_at", "finished_at", "holds")})
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        for row in rows:
            row["reason"] = _reason(exc)
    else:
        for f, row in zip(fixtures, rows):
            try:
                row.update(_pair(f, payload, plan["book"], seal, plan["max_age_seconds"],
                                 _clock(r["retrieved_at"]), row["actual_start"]))
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                row["reason"] = _reason(exc)
    report.update(proxy_n=sum(x["status"] == "PRESTART_PROXY" for x in rows),
                  reasons=dict(Counter(x["reason"] for x in rows)))
    return report


def _reason(exc):
    return str(exc) if isinstance(exc, _Hold) else "INVALID_OR_MISSING_RECEIPT_FIELD"


def reviewed_subset(exports, *, book, close_bundles=()):
    """Diagnostic only. No arbitrary CSV admission or caller-supplied status flags."""
    from pipelines.cards import cross_sport_clv_dataset as clv
    from pipelines.cards import cross_sport_dataset as dataset
    from pipelines.cards import cross_sport_scorecard as scorecard

    _require(isinstance(book, str) and book.strip(), "BOOK_REQUIRED")
    exports, bundles = list(map(Path, exports)), list(map(Path, close_bundles))
    _require(all(p.suffix.lower() == ".json" for p in exports + bundles), "JSON_REQUIRED")
    # Validate as one cohort to detect conflicting vintages across different files.
    rows = dataset.build_table(exports, book=book)
    rows = clv.enrich_clv_table(rows, exports + bundles, book=book)
    selected = [r for r in rows if r["sport"] == "NBA" and r["market"] == "moneyline"]
    admitted = [r for r in selected if r["status"] == "ADMITTED" and r["book"] == book]
    scoring, moves, close_holds = [], [], Counter()
    for r in scorecard.normalized_native(admitted):
        p, q = r["p_model"], r["p_market"]  # Both canonical HOME probabilities.
        relation = "TIE" if .5 in (p, q) else "FAVORITE" if (p > .5) == (q > .5) else "UNDERDOG"
        band = "GE_60" if max(p, 1-p) >= .6 else "LT_60"
        scoring.append(dict(r, evidence_cohort=f"DIAGNOSTIC_{band}_{relation}"))
        if not scorecard.admitted(r):
            close_holds.update(r["clv_reasons"])
        elif not (r["clv_native_parent_sha256"] == r["parent_row_sha256"]
                  and r["clv_entry_file_sha256"] == r["quote_source_sha256"]
                  and r["clv_reference_book"] == book and r["clv_settlement"] == r["settlement"]
                  and _clock(r["clv_cutoff"]) == _clock(r["cutoff"])):
            close_holds["INCONSISTENT_CUTOFF_BINDINGS"] += 1
            scoring[-1]["clv_status"] = "EXCLUDED"
        else:
            moves.append(dict(event_id=r["event_id"], model=r["model"], side=r["clv_selected_side"],
                              clv_pp=r["clv_pp"]))
    return dict(source_n=len(rows), nba_winner_n=len(selected), cutoff_n=len(admitted),
                unique_games=len({r["event_id"] for r in admitted}), slates=len({r["slate"] for r in admitted}),
                excluded=dict(Counter(reason for r in selected for reason in r["reasons"])),
                close_n=len(moves), close_holds=dict(close_holds), clv=moves or None,
                qualification_credit=0, policy="RED/HOLD", action_authority=False, market_overlay=False,
                pick="NO_PICK", official_units=0,
                scores=[s for s in scorecard.score_groups(scoring) if s["source_rows"]])
