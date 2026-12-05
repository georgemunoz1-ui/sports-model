"""Score and aggregate the fixed six-week extension with separate odds sources."""

from collections import Counter
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from models.common import discrete_research as D
from research.cbb_holdout_summary import (
    ARMS,
    COUNTS,
    closing_contract_summary,
    validate_day,
)
from scripts import capture_cbb_closing_benchmark as prices
from scripts import score_frozen_cbb_closes as grader

BASE = grader.HERE
EXT = BASE.parent / "cbb_calibration_extension_20261205"
PROTOCOL_SHA = "ac945b8493d870d08464dd4f2cf9e8dfbd0375b20eb1d48f7adf917799aab415"
PUBLIC = "ESPN_DRAFTKINGS_CAPTURED_PRETIP"
AUTH = "AUTHENTICATED_PROVIDER_MULTIBOOK_CLOSE"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def public_offers(panel, market):
    games = {
        r["event_id"]: r for r in panel["rows"] if r["status"] == "FORECAST_GENERATED"
    }
    rows = grader.indexed(market["rows"], "event_id")
    if (
        market["schema"] != "sports.cbb.market.shadow.v1"
        or market["action_authority"] is not False
        or market["date"] != panel["date"]
        or market["frozen_parent_sha256"] != panel["native_card_sha256"]
        or set(games) != set(rows)
    ):
        raise ValueError("Public pregame market does not match the frozen parent")
    result = {}
    for eid, row in rows.items():
        if row["status"] != "DIAGNOSTIC_RETRIEVAL_TIME_ONLY":
            continue
        g = games[eid]
        if (
            row["book"] != "DraftKings"
            or row["settlement"] != grader.SETTLEMENT
            or row["source_url"]
            != "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary?event="
            + eid.split(":")[1]
            or not D.stamp(row["quote_retrieved_at_utc"])
            <= D.stamp(panel["forecast_cutoff"])
            <= D.stamp(market["created_at_utc"])
            < min(D.stamp(g["start_time_utc"]), D.stamp(g["pregame_cutoff_utc"]))
        ):
            raise ValueError("Public quote source, time or settlement mismatch")
        D.source_hash(row["source_sha256"])
        quotes = [q for q in row["contracts"] if q["product"] == "margin"]
        if not quotes:
            continue
        sides = grader.indexed(quotes, "side")
        if set(sides) != {"home", "away"}:
            raise ValueError("Missing opposite side of spread")
        home, away = sides["home"], sides["away"]
        line = prices.line(home["line"])
        if line != -prices.line(away["line"]):
            raise ValueError("Opposite spread lines do not match")
        a, b = [
            prices.implied(prices.american(q["american_price"])) for q in (home, away)
        ]
        result[eid] = dict(
            event_id=eid,
            market="spread",
            side="home",
            line=line,
            n_books=1,
            books=[{"book": "DraftKings"}],
            response_sha256=row["source_sha256"],
            p_no_vig_decisive=a / (a + b),
        )
    return result


def supplement(panel, market, official, day, ats_model):
    offers = public_offers(panel, market)
    verified = grader.indexed(day["totals"], "event_id")
    finals = (
        grader.indexed(official["rows"], "event_id") if official is not None else {}
    )
    games = grader.indexed(panel["rows"], "event_id")
    contracts = []
    for eid in sorted(offers.keys() & verified.keys()):
        final = finals[eid]
        if final["result_sha256"] != verified[eid]["result_sha256"]:
            raise ValueError("Final evidence differs between market cohorts")
        contracts.append(grader.contract(games[eid], offers[eid], final, ats_model))
    return dict(source=PUBLIC, offered=len(offers), contracts=contracts)


def summarize(receipts, now=None):
    protocol = grader.pinned(EXT / "protocol.json", PROTOCOL_SHA)
    first, last = [
        date.fromisoformat(protocol[k]) for k in ("first_slate", "last_slate")
    ]
    days = {
        (first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)
    }
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        raise ValueError("A timezone-aware as-of is required")
    counted, used, all_eligible = {}, set(), set()
    cohorts = {AUTH: [], PUBLIC: []}
    counts = Counter()
    pins = dict(
        protocol=PROTOCOL_SHA,
        ats_model=protocol["ats"]["file_sha256"],
        total_model=protocol["totals"]["file_sha256"],
    )
    for receipt in receipts:
        if receipt["schema"] == "sports.cbb_verified_empty_study_day.v1":
            day = receipt["date"]
            if (
                receipt["action_authority"] is not False
                or day not in days
                or day in counted
                or receipt["protocol_sha256"] != PROTOCOL_SHA
                or receipt["eligible_ids"]
                or D.stamp(receipt["written_at_utc"]) > clock
                or D.stamp(receipt["written_at_utc"])
                .astimezone(grader.PACIFIC)
                .date()
                .isoformat()
                <= day
            ):
                raise ValueError("Invalid empty slate receipt")
            D.source_hash(receipt["pregame_sha256"])
            for evidence in (receipt["pregame_census"], receipt["postgame_census"]):
                if (
                    evidence["date"] != day
                    or evidence["espn_events"] != 0
                    or evidence["ncaa_events"] != 0
                ):
                    raise ValueError("Conflicting empty slate evidence")
                for key in ("manifest_sha256", "coverage_sha256"):
                    D.source_hash(evidence[key])
                urls = {r["url"] for r in evidence["sources"]}
                if (
                    sum(s.startswith("https://sdataprod.ncaa.com/") for s in urls) != 2
                    or sum(
                        s.startswith(
                            "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard?"
                        )
                        for s in urls
                    )
                    != 3
                ):
                    raise ValueError("Empty slate needs both publishers")
                for r in evidence["sources"]:
                    D.source_hash(r["sha256"])
            if (
                receipt["pregame_census"]["manifest_sha256"]
                == receipt["postgame_census"]["manifest_sha256"]
            ):
                raise ValueError("Empty slate requires an independent postgame capture")
            counted[day] = "FINALIZED"
            continue
        if (
            receipt["schema"] != "sports.cbb_extended_day.v1"
            or receipt["action_authority"] is not False
        ):
            raise ValueError("Invalid extension receipt")
        day, public = receipt["grade"], receipt["public"]
        date_key = day["date"]
        events = validate_day(day, pins, days)
        eligible = set(receipt["eligible_ids"])
        if (
            len(eligible) != len(receipt["eligible_ids"])
            or len(eligible) != day["counts"]["eligible"]
            or not events <= eligible
            or eligible & all_eligible
            or date_key in counted
            or events & used
            or D.stamp(receipt["written_at_utc"]) > clock
            or date.fromisoformat(date_key) > clock.astimezone(grader.PACIFIC).date()
        ):
            raise ValueError(
                "Invalid coverage, future receipt, duplicate date or event"
            )
        used.update(events)
        all_eligible.update(eligible)
        counted[date_key] = day["status"]
        counts.update({k: day["counts"][k] for k in COUNTS})
        D.source_hash(receipt["market_sha256"])
        public_rows = grader.indexed(public["contracts"], "event_id")
        if (
            public["source"] != PUBLIC
            or not set(public_rows) <= events
            or not len(public_rows) <= public["offered"] <= len(eligible)
        ):
            raise ValueError("Public contract coverage mismatch")
        for row in public_rows.values():
            if (
                row["books"] != ["DraftKings"]
                or row["n_books"] != 1
                or row["market"] != "spread"
                or row["side"] != "home"
                or row["outcome"] not in {"win", "loss", "push"}
            ):
                raise ValueError("Public odds cohort includes the wrong market")
            D.source_hash(row["response_sha256"])
        cohorts[PUBLIC].extend((date_key, r) for r in public_rows.values())
        cohorts[AUTH].extend(
            (date_key, r) for r in day["contracts"] if r["market"] == "spread"
        )
    complete = (
        clock.astimezone(ZoneInfo(protocol["timezone"])).date() > last
        and set(counted) == days
        and set(counted.values()) == {"FINALIZED"}
    )
    rules = protocol["inference"]
    results = {}
    for name, rows in cohorts.items():
        decisive = [
            (d, r)
            for d, r in rows
            if r["outcome"] != "push"
            and all(r[a]["p_decisive"] is not None for a in ARMS)
        ]
        n, n_days = len(decisive), len({d for d, _ in decisive})
        ok = (
            complete
            and n >= rules["required_decisive_games"]
            and n_days >= rules["minimum_distinct_slates"]
        )
        results[name] = dict(
            paired_decisive=n,
            contributing_slates=n_days,
            pushes=sum(r["outcome"] == "push" for _, r in rows),
            calibration=closing_contract_summary(rows, "spread") if ok else None,
            status="EVALUATED" if ok else "WITHHELD",
        )
    return dict(
        schema="sports.cbb_extended_calibration_summary.v1",
        protocol_sha256=PROTOCOL_SHA,
        window_complete=complete,
        missing_dates=sorted(days - counted.keys()),
        counts=dict(counts),
        cohorts=results,
        decision="HOLD",
        official_units=0,
        action_authority=False,
    )
