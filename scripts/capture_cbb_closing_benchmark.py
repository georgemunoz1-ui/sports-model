"""Capture finalized CBB full-game book closes from the SportsGameOdds v2 HTTPS API.

Use --board with {"events": [{"event_id": "...", "home": "...", "away": "...",
"start_time_utc": "..."}]}. Use full team names and an explicit canonical event ID.
The authenticated capture saves the raw responses and a valuation-only benchmark.
This program reads outcome-free board fields and never fits or registers forecasts.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
from statistics import median
from urllib.parse import urlencode

HOST = "api.sportsgameodds.com"
PATH = "/v2/events"
SETTLEMENT = "FULL_GAME_INCLUDING_OVERTIME"
# Prespecified, distinct book brands. Aggregators and secondary feeds are excluded.
BOOKS = ("draftkings", "fanduel", "betmgm", "caesars", "pinnacle", "circa", "novig")
MARKETS = {
    "spread": ("points-home-game-sp-home", "points-away-game-sp-away", "Spread", "home"),
    "total": ("points-all-game-ou-over", "points-all-game-ou-under", "OverUnder", "over"),
}
SCHEMA = "sports.sgo_closing_benchmark.v1"


def time(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("UTC offset required")
    return stamp.astimezone(timezone.utc)


def text_key(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("team or event identity missing")
    return " ".join(value.strip().casefold().split())


def game_key(home, away, start):
    return text_key(home), text_key(away), time(start)


def validate_board(board):
    games = board["events"]
    if not games:
        raise ValueError("empty target board")
    ids = set()
    keys = set()
    for game in games:
        canonical = game["event_id"]
        if not isinstance(canonical, str) or not canonical.startswith("CBB:") or len(canonical) <= 4:
            raise ValueError("expected canonical CBB event ID")
        key = game_key(game["home"], game["away"], game["start_time_utc"])
        if key[0] == key[1] or canonical in ids or key in keys:
            raise ValueError("ambiguous board identity")
        keys.add(key)
        ids.add(canonical)
    return games


def number(value):
    if isinstance(value, bool):
        raise ValueError("boolean in numeric price or line")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite price or line")
    return result


def line(value):
    point = number(value)
    if not (2 * point).is_integer():
        raise ValueError("integer or half-point line required")
    return point


def american(value):
    price = number(value)
    if abs(price) < 100 or not price.is_integer():
        raise ValueError("invalid American odds")
    return int(price)


def implied(price):
    return 100 / (100 + price) if price > 0 else price / (price - 100)


def paired_line(left, right, field, stage):
    a, b = line(left[stage + field]), line(right[stage + field])
    if (field == "Spread" and a != -b) or (field == "OverUnder" and (a != b or a <= 0)):
        raise ValueError("opposing line mismatch")
    return a


def capture_page(params, key):
    connection = http.client.HTTPSConnection(HOST, timeout=30)
    try:
        connection.request("GET", PATH + "?" + urlencode(params), headers={"x-api-key": key, "Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            # Never echo an error body or a credential-bearing request.
            raise ValueError(f"provider returned HTTP {response.status}")
        return response.read()
    finally:
        connection.close()


def book_pairs(event, market):
    left_id, right_id, field, _ = MARKETS[market]
    odds = event.get("odds", {})
    left, right = odds.get(left_id, {}), odds.get(right_id, {})
    rows, excluded = [], Counter()
    for expected, opposite, record in ((left_id, right_id, left), (right_id, left_id, right)):
        if record.get("oddID") != expected or record.get("opposingOddID") != opposite:
            return rows, {"MISSING_OR_MISMATCHED_MARKET_PAIR": 1}
    for book in BOOKS:
        a, b = (side.get("byBookmaker", {}).get(book) for side in (left, right))
        if not a and not b:
            continue
        try:
            point = paired_line(a, b, field, "close")
            p, q = american(a["closeOdds"]), american(b["closeOdds"])
        except (KeyError, ValueError, TypeError, OverflowError):
            excluded["MISSING_OR_INVALID_TWO_SIDED_CLOSE"] += 1
            continue
        first, second = implied(p), implied(q)
        try:
            opening = paired_line(a, b, field, "open")
        except (KeyError, ValueError, TypeError, OverflowError):
            opening = None
        rows.append(dict(book=book, line=point, american_price=p, opposing_american_price=q,
                         p_no_vig_decisive=first / (first + second), overround=first + second - 1,
                         opening_line=opening, closing_minus_opening_line=point - opening if opening is not None else None))
    return rows, dict(excluded)


def benchmark(games, pages, acquisition_failure=None):
    by_key = defaultdict(list)
    provider_ids = set()
    for receipt, event_list in pages:
        for event in event_list:
            if (event.get("type") != "match" or event.get("leagueID") != "NCAAB"
                    or event.get("sportID") != "BASKETBALL"):
                continue
            try:
                teams, status = event["teams"], event["status"]
                key = game_key(teams["home"]["names"]["long"], teams["away"]["names"]["long"], status["startsAt"])
                provider_id = event["eventID"]
                text_key(provider_id)
            except (ValueError, TypeError, KeyError):
                continue
            if provider_id in provider_ids:
                raise ValueError("repeated provider event across response pages")
            provider_ids.add(provider_id)
            by_key[key].append((event, receipt))
    consensus, coverage = [], []
    for game in games:
        matches = by_key[game_key(game["home"], game["away"], game["start_time_utc"])]
        reason = acquisition_failure
        if not reason and len(matches) != 1:
            reason = "NO_UNIQUE_HOME_AWAY_START_MATCH"
        if not reason:
            event, receipt = matches[0]
            status = event["status"]
            if (status.get("finalized") is not True or status.get("cancelled") is not False
                    or time(receipt["retrieved_at_utc"]) <= time(status["startsAt"])):
                reason = "EVENT_NOT_VERIFIED_COMPLETED"
        for market, (_, _, _, side) in MARKETS.items():
            coverage_row = dict(event_id=game["event_id"], market=market, n_close_pairs=0,
                                n_consensus_lines=0, reason=reason)
            coverage.append(coverage_row)
            if reason:
                continue
            pairs, rejected = book_pairs(event, market)
            by_line = defaultdict(list)
            for pair in pairs:
                by_line[pair["line"]].append(pair)
            coverage_row.update(n_close_pairs=len(pairs), excluded_book_pairs=rejected,
                                books_per_line={str(k): len(v) for k, v in sorted(by_line.items())})
            for point, books in sorted(by_line.items()):
                if len(books) < 2:
                    continue
                consensus.append(dict(event_id=game["event_id"], provider_event_id=event["eventID"],
                                      home=game["home"], away=game["away"], start_time_utc=game["start_time_utc"],
                                      league="CBB", settlement=SETTLEMENT, period="game", market=market, side=side,
                                      line=point, p_no_vig_decisive=median(b["p_no_vig_decisive"] for b in books),
                                      n_books=len(books), books=books, **receipt,
                                      verification_scope="PROVIDER_DESIGNATED_BOOK_CLOSE_AT_START"))
                coverage_row["n_consensus_lines"] += 1
            if not coverage_row["n_consensus_lines"]:
                coverage_row["reason"] = "INSUFFICIENT_DISTINCT_BOOKS_AT_COMMON_LINE"
    covered = sum(r["n_consensus_lines"] > 0 for r in coverage)
    return dict(schema=SCHEMA, status="COMPLETED" if covered == len(coverage) else "PARTIAL" if covered else "ACQUIRE_REQUIRED",
                action_authority=False, used_as_model_input=False, source="SportsGameOdds v2",
                provider_docs="https://sportsgameodds.com/docs/data-types/odds", books_requested=BOOKS,
                method="median per-book proportional no-vig probability conditional on decisive settlement",
                verification_scope="historical book close fields at event start; original observation clock unavailable",
                target_events=len(games), target_event_markets=len(coverage), covered_event_markets=covered,
                coverage=coverage, consensus=consensus)


def query(games):
    starts = [time(g["start_time_utc"]) for g in games]
    if max(starts) - min(starts) > timedelta(hours=36):
        raise ValueError("one slate per capture")
    return dict(leagueID="NCAAB", type="match", finalized="true", includeOpenCloseOdds="true",
                oddID=",".join(pair[0] for pair in MARKETS.values()), includeOpposingOdds="true",
                startsAfter=(min(starts)-timedelta(seconds=1)).isoformat(),
                startsBefore=(max(starts)+timedelta(seconds=1)).isoformat(), bookmakerID=",".join(BOOKS))


def capture(board_path, output):
    raw_board = board_path.read_bytes()
    games = validate_board(json.loads(raw_board))
    params = query(games)
    key = os.environ.get("SPORTSGAMEODDS_API_KEY")
    output.mkdir(parents=True, exist_ok=False)
    pages, receipts, seen = [], [], set()
    failure = None if key else "SPORTSGAMEODDS_API_KEY_UNCONFIGURED"
    while not failure:
        try:
            raw = capture_page(params, key)
            retrieved = datetime.now(timezone.utc).isoformat()
            digest = hashlib.sha256(raw).hexdigest()
            name = f"response-{len(receipts)+1:03}.json"
            (output / name).write_bytes(raw)
            receipt = dict(response_sha256=digest, retrieved_at_utc=retrieved, raw_file=name,
                           request_url="https://" + HOST + PATH + "?" + urlencode(params))
            receipts.append(receipt)
            payload = json.loads(raw)
            if payload.get("success") is not True or not isinstance(payload.get("data"), list):
                raise ValueError("unexpected response envelope")
            pages.append((receipt, payload["data"]))
            cursor = payload.get("nextCursor")
            if not cursor:
                break
            if not isinstance(cursor, str) or cursor in seen:
                raise ValueError("invalid pagination")
            seen.add(cursor)
            params["cursor"] = cursor
        except (OSError, ValueError, http.client.HTTPException) as exc:
            failure = f"INCOMPLETE_PROVIDER_ACQUISITION: {exc}"
    report = benchmark(games, [] if failure else pages, failure)
    report.update(board_sha256=hashlib.sha256(raw_board).hexdigest(), source_pages=receipts,
                  checked_at_utc=datetime.now(timezone.utc).isoformat(), acquisition_failure=failure)
    (output / "benchmark.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


def verify_capture(board_path, capture_dir, *, expected_sha256):
    """Reparse the exact source pages pinned by a separately trusted capture digest."""
    raw_report = (capture_dir / "benchmark.json").read_bytes()
    if hashlib.sha256(raw_report).hexdigest() != expected_sha256:
        raise ValueError("unrecognized capture digest")
    report = json.loads(raw_report)
    raw_board = board_path.read_bytes()
    board_hash = hashlib.sha256(raw_board).hexdigest()
    if report["board_sha256"] != board_hash:
        raise ValueError("target board digest mismatch")
    games = validate_board(json.loads(raw_board))
    params = query(games)
    pages = []
    failure = report["acquisition_failure"]
    receipts = report["source_pages"]
    checked = time(report["checked_at_utc"])
    if not failure and not receipts:
        raise ValueError("completed acquisition requires source pages")
    for idx, receipt in enumerate(receipts, start=1):
        name = f"response-{idx:03}.json"
        url = "https://" + HOST + PATH + "?" + urlencode(params)
        if (receipt["raw_file"] != name or receipt["request_url"] != url
                or time(receipt["retrieved_at_utc"]) > checked):
            raise ValueError("capture page identity mismatch")
        raw = (capture_dir / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != receipt["response_sha256"]:
            raise ValueError("raw response digest mismatch")
        if failure:
            continue
        page = json.loads(raw)
        if page.get("success") is not True or not isinstance(page.get("data"), list):
            raise ValueError("invalid captured page")
        pages.append((receipt, page["data"]))
        cursor = page.get("nextCursor")
        if bool(cursor) != (idx < len(receipts)):
            raise ValueError("incomplete captured page chain")
        if cursor:
            params["cursor"] = cursor
    rebuilt = benchmark(games, pages, failure)
    rebuilt.update(board_sha256=board_hash, source_pages=receipts, checked_at_utc=report["checked_at_utc"],
                   acquisition_failure=failure)
    # JSON conversion maps this module's immutable requested-books tuple to its wire representation.
    if json.loads(json.dumps(rebuilt, allow_nan=False)) != report:
        raise ValueError("reported close benchmark does not match raw source")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path, help="New immutable capture directory")
    parser.add_argument("--verify-sha256", help="Replay an existing capture using its independently retained digest")
    args = parser.parse_args()
    if args.verify_sha256:
        result = verify_capture(args.board, args.output_dir, expected_sha256=args.verify_sha256)
    else:
        result = capture(args.board, args.output_dir)
    print(json.dumps({k: result[k] for k in ("status", "target_events", "target_event_markets", "covered_event_markets")}))
    raise SystemExit(0 if result["status"] == "COMPLETED" else 2)
