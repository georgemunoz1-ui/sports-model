"""Manual research acquisition. Preserve reported opening and latest fields separately.

No scoreboard fallback, odds API key, forecast consumption, selection, or close
certification. The provider's calendar uses Eastern dates. Only complete price
sets for the requested date and period are retained. A provider page can include
several weeks of fixtures, including completed events.
"""
import argparse
import collections
import datetime as dt
import hashlib
import http.client
import json
import math
import re
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import time
from zoneinfo import ZoneInfo

EAST = ZoneInfo("America/New_York")
LEAGUES = {
    "CFB": ("college-football", "NCAAF"), "NFL": ("nfl-football", "NFL"),
    "NBA": ("nba-basketball", "NBA"), "CBB": ("ncaa-basketball", "NCAAB"),
    "WNBA": ("wnba-basketball", "WNBA"), "MLB": ("mlb-baseball", "MLB"),
    "NHL": ("nhl-hockey", "NHL"), "MLS": ("major-league-soccer", "MLS"),
}
MARKETS = {"ML": ("money-line", "Money Line", "MoneyLine"),
           "ATS": ("pointspread", "Point Spread", "Pointspread"),
           "TOTAL": ("totals", "Totals", "Total")}
LIMIT = 8000000


def url_for(league, market, period, date):
    slug = LEAGUES[league][0]
    default = "ML" if league in ("MLB", "MLS", "NHL") else "ATS"
    path = "" if period == "FG" and market == default else (
        MARKETS[market][0] + "/" + {"FG": "full-game", "1H": "1st-half"}[period] + "/")
    return f"https://www.sportsbookreview.com/betting-odds/{slug}/{path}?date={date}"


def stamp(value):
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("NAIVE_CLOCK")
    return t.astimezone(dt.timezone.utc)


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def pair(offer, market, league):
    check(isinstance(offer, dict), "NO_PRICE")
    if market == "TOTAL":
        keys = ["over", "under"]
        a = b = offer.get("total")
    else:
        keys = ["home", "away"]
        a, b = offer.get("homeSpread"), offer.get("awaySpread")
    if market == "ML":
        check(a is None and b is None, "UNEXPECTED_HANDICAP")
        if league == "MLS":
            keys.append("draw")
        else:
            check(offer.get("drawOdds") in (None, 0), "UNEXPECTED_DRAW")
    else:
        check(all(type(x) in (int, float) and math.isfinite(x) for x in (a, b)), "BAD_LINE")
        check(a > 0 if market == "TOTAL" else a == -b, "UNPAIRED_LINE")
    odds = {key: offer.get(key + "Odds") for key in keys}
    check(all(type(x) is int and abs(x) >= 100 for x in odds.values()), "INCOMPLETE_ODDS")
    return {"home_line_or_total": a, "american": odds}


def parse(raw, league, market, period, date, retrieved):
    captured = stamp(retrieved)
    scripts = re.findall(rb'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    check(len(scripts) == 1, "NO_UNIQUE_BOARD")
    board = json.loads(scripts[0])
    page = board["props"]["pageProps"]
    q = board["query"]
    base = market == ("ML" if league in ("MLB", "MLS", "NHL") else "ATS")
    check(q["date"] == date and q["league"] == LEAGUES[league][0], "QUERY_IDENTITY")
    if base and period == "FG":
        check("oddsType" not in q and "oddsScope" not in q, "WRONG_DEFAULT_ROUTE")
    else:
        check(q.get("oddsType") == MARKETS[market][0] and q.get("oddsScope") ==
              ["full-game" if period == "FG" else "1st-half"], "WRONG_QUERY_MARKET")
    expected = LEAGUES[league][1]
    check(page["league"] == expected, "WRONG_LEAGUE")
    scope = page["stringScope"].strip()
    check(scope == (("1st Half " if period == "1H" else "") + MARKETS[market][1])
          or (period == "FG" and base and not scope), "WRONG_PERIOD_OR_MARKET")
    holds = collections.Counter()
    entries, events, quotes = [], [], []
    for table in page["oddsTables"]:
        check(table["league"] == expected, "TABLE_LEAGUE")
        model = table["oddsTableModel"]
        names = [item["machineName"] for item in model["sportsbooks"]]
        for game in model["gameRows"]:
            for i, item in enumerate(game.get("oddsViews") or []):
                if item is not None:
                    check(i < len(names) and item["sportsbook"] == names[i], "WRONG_BOOK_COLUMN")
            entries.append(game)
    ids = collections.Counter(g["gameView"]["gameId"] for g in entries)
    for entry in entries:
        gv = entry["gameView"]
        start = stamp(gv["startDate"])
        if start.astimezone(EAST).date().isoformat() != date:
            holds["OUTSIDE_DATE"] += 1
            continue
        eid = gv["gameId"]
        h, a = gv["homeTeam"]["fullName"], gv["awayTeam"]["fullName"]
        if (type(eid) is not int or eid <= 0 or ids[eid] != 1 or gv["leagueName"] != expected
                or not all(isinstance(x, str) and x.strip() for x in (h, a)) or h == a):
            holds["INVALID_OR_DUPLICATE_EVENT"] += 1
            continue
        event = dict(league=league, provider_event_id=eid, home=h, away=a,
                     scheduled_start=start.isoformat(), provider_status=gv["status"])
        events.append(event)
        slots = [o for o in entry["oddsViews"] or [] if isinstance(o, dict)]
        books = collections.Counter(o.get("sportsbook") for o in slots)
        if not slots:
            holds["EVENT_WITHOUT_BOOKS"] += 1
        for o in slots:
            book = o.get("sportsbook")
            if (not isinstance(book, str) or not book.strip() or books[book] != 1
                    or o.get("gameId") != eid or o.get("viewType") !=
                    MARKETS[market][2] + "DataOpeningAndLatestOddsDataView"):
                holds["INVALID_OR_DUPLICATE_BOOK"] += 1
                continue
            for key in ("openingLine", "currentLine"):
                try:
                    value = pair(o.get(key), market, league)
                except ValueError as exc:
                    holds[key + "_" + str(exc)] += 1
                    continue
                if key == "openingLine":
                    kind = "REPORTED_OPEN"
                elif captured < start and gv["status"] == "6":
                    kind = "PRESTART_RETRIEVAL_ONLY"
                else:
                    holds["LATEST_EXCLUDED_STARTED_OR_UNKNOWN"] += 1
                    continue
                quotes.append(dict(**event, sportsbook=book, market=market, period=period,
                                   kind=kind, timestamp_source=None, timestamp_captured=retrieved,
                                   grade="IDENTIFIED_UNCONFIRMED", **value))
    return dict(events=events, quotes=quotes, holds=dict(holds), supplied_events=len(entries),
                country=page.get("countryCode"), region=page.get("regionCode"))


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _response(url, rec):
    request = Request(url, headers={"User-Agent": "sports-model-research/1"})
    for attempt in range(2):
        try:
            return urlopen(request, timeout=15)
        except (HTTPError, URLError, TimeoutError, ConnectionResetError) as exc:
            status = getattr(exc, "code", None)
            if (attempt or getattr(exc, "url", url) != url or
                    not (status in (502, 503, 504) or isinstance(getattr(exc, "reason", exc),
                                                                (TimeoutError, ConnectionResetError)))):
                raise
            # Denials, throttling, redirects and parse errors are never retried.
            if isinstance(exc, HTTPError):
                exc.close()
            rec["retry"] = dict(first_failure=utc(), status=status, error=type(exc).__name__)
            time.sleep(1)
            rec["retry"]["requested"] = utc()


def capture(folder, date, league, period, market):
    url = url_for(league, market, period, date)
    rec = dict(league=league, period=period, market=market, url=url, requested=utc(),
               date_et=date, quotes=[], events=[], holds={}, status="FAILED")
    try:
        with _response(url, rec) as response:
            rec.update(http=response.status, final_url=response.url)
            check(response.url == url, "REDIRECT_REVIEW")
            b = response.read(LIMIT+1)
            check(len(b) <= LIMIT, "RESPONSE_LIMIT")
        file = f"{league}-{period}-{market}.html"
        rec.update(retrieved=utc(), file=file, sha256=hashlib.sha256(b).hexdigest())
        with (folder/file).open("xb") as out:
            out.write(b)
        rec.update(parse(b, league, market, period, date, rec["retrieved"]))
        rec["status"] = ("PARSED" if rec["quotes"] else
                         "NO_COMPLETE_QUOTES" if rec["events"] else "NO_MATCHED_FIXTURES")
    except (OSError, http.client.HTTPException, AttributeError, ValueError, KeyError, TypeError, OverflowError) as exc:
        rec.update(error=str(exc)[:200], finished=utc())
    return rec


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--date", required=True, type=dt.date.fromisoformat, help="Eastern calendar date")
    p.add_argument("--leagues", choices=LEAGUES, nargs="+", default=list(LEAGUES))
    p.add_argument("--first-half", action="store_true", help="Additionally scan football and basketball halves")
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    report = dict(schema="research.public_books.v1", source="Sportsbook Review",
                  parser_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  action_authority=False, close_verified=False, forecast_input=False,
                  independent_book_witness=False, pages=[])
    for league in dict.fromkeys(args.leagues):
        halves = args.first_half and league in ("CFB", "NFL", "CBB", "NBA", "WNBA")
        for period in (["FG", "1H"] if halves else ["FG"]):
            for market in MARKETS:
                rec = capture(args.output, args.date.isoformat(), league, period, market)
                report["pages"].append(rec)
                print(league, period, market, rec["status"], len(rec["events"]),
                      len(rec["quotes"]), rec.get("error", ""), flush=True)
    with (args.output/"report.json").open("x") as f:
        json.dump(report, f, sort_keys=True, allow_nan=False)
    with (args.output/"manifest.json").open("x") as f:
        json.dump({path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                   for path in args.output.iterdir() if path.name != "manifest.json"}, f, sort_keys=True)
    return 2 if any(r["status"] != "PARSED" for r in report["pages"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
