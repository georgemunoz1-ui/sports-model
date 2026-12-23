"""Retain public full-game board pages and separately label reported openers.

All active pairs are observed at capture time only. The legacy VSiN reader
remains available for archived displays. No prices are sent to model input.
"""
import argparse
from collections import Counter, defaultdict
import datetime as dt
import hashlib
import http.client
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import source_alt_books as alt, source_bettingpros as bp, source_scoresandodds as sao
from scripts import source_bettingpros_mls as mls
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SLUGS = {"NBA": "nba", "NFL": "nfl", "CFB": "college-football",
         "CBB": "college-basketball", "NHL": "nhl"}
LEAGUES = (*alt.VEGAS_SLUGS, "MLS")
ET = ZoneInfo("America/New_York")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def addresses(league, day=None):
    if league == "MLS":
        return {mls.ROUTE: mls.index_url(day)} if day is not None else {}
    routes = {"VegasInsider": alt.vegas_url(league)}
    if league in SLUGS:
        routes["SportsLine"] = f"https://www.sportsline.com/{SLUGS[league]}/odds/"
    if day is not None:
        routes.update(bp.urls(league, day))
        pair = sao.urls(league,day)
        if pair:
            routes["ScoresAndOdds"] = pair[0]
    return routes


def parser_hashes():
    return {module.__name__: hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
            for module in (alt, bp, sao, mls)}


def publisher(route):
    return route.partition("-")[0]


def instant(s):
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    require(t.utcoffset() is not None, "NAIVE_TIME")
    return t


def sportsline(body, league, day):
    text = body.decode().replace('\\"', '"')
    seen, rows, holds = {}, [], Counter()
    for hit in re.finditer(r'\{"__typename":"OddsCompetitionDTO"', text):
        g, _ = json.JSONDecoder().raw_decode(text, hit.start())
        eid = g["id"]
        if eid in seen:
            require(seen[eid] == g, "DUPLICATE_CONFLICT")
            continue
        seen[eid] = g
        require(g["league"] == {"CFB": "NCAAF", "CBB": "NCAAB"}.get(league, league), "LEAGUE")
        start = instant(g["scheduledTime"])
        if start.astimezone(ET).date() != day:
            holds["OTHER_DATE"] += 1
            continue
        if g.get("deleted") or not eid or not g["homeTeamId"] or not g["awayTeamId"] or g["homeTeamId"] == g["awayTeamId"]:
            holds["INVALID_EVENT"] += 1
            continue
        for book, markets in (g.get("sportsBookOdds") or {}).items():
            if not book or book == "consensus" or not markets:
                continue
            for market in ("moneyline", "spread", "total"):
                data = markets.get(market) or {}
                sides = ("over", "under") if market == "total" else ("home", "away")
                prices = {k: v for k, v in data.items() if isinstance(v, dict) and v.get("openingOutcomeOdds")}
                if set(prices) != set(sides):
                    holds["EXTRA_OR_MISSING_SIDE" if prices else "NO_OPENER"] += 1
                    continue
                try:
                    odds, lines = {}, {}
                    for side in sides:
                        q = prices[side]
                        require(q["side"].lower() == side, "SIDE")
                        if side in ("home", "away"):
                            require(q["teamId"] == g[side+"TeamId"], "TEAM")
                        p = q["openingOutcomeOdds"]
                        require(re.fullmatch(r'[+-]\d+', str(p)) and abs(int(p)) >= 100, "PRICE")
                        odds[side] = int(p)
                        if market != "moneyline":
                            line = q["openingValue"]
                            require(type(line) in (str, float, int) and math.isfinite(float(line)), "LINE")
                            lines[side] = float(line)
                    if market == "spread":
                        require(lines["home"] == -lines["away"], "SPREAD")
                    if market == "total":
                        require(lines["over"] == lines["under"] > 0, "TOTAL")
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    holds["UNRECONCILED_PAIR"] += 1
                    continue
                rows.append(dict(event_id=eid, label=g["abbr"], start=g["scheduledTime"],
                                 status=g["competitionStatus"], home_id=g["homeTeamId"],
                                 away_id=g["awayTeamId"], book=book, market=market,
                                 period="FG", quote_time=None, kind="REPORTED_OPEN",
                                 lines=lines, american=odds))
    return dict(rows=rows, holds=dict(holds), page_events=len(seen))


class _VsinBoard(HTMLParser):
    """Collect only book headers and opening/road/home cells, in document order."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.headers = []
        self.body = self.cell = self.row = None
        self.in_head = False
        self.openings = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()
        if tag in ("table", "thead"):
            self.in_head = tag == "thead"
            self.headers = []
        elif self.in_head and tag == "th" and "sp-book-group" in classes:
            self.cell = []
            self.headers.append((attrs.get("colspan"), self.cell))
        elif tag == "tbody":
            self.body = []
            self.period = {"sp-tbody-fg": "FG", "sp-tbody-1h": "1H"}.get(next(iter(classes), ""))
        elif tag == "tr" and self.body is not None:
            self.row = {"cells": [], "classes": set(), "buttons": []}
            if "sp-row-open" in classes:
                self.openings.append((self.period, self.headers, self.body, len(self.body)))
            self.body.append(self.row)
        elif tag == "td" and self.row is not None:
            self.cell = []
            self.row["cells"].append(self.cell)
            self.row["classes"].update(classes)
        elif tag == "button" and "sp-detail-btn" in classes and self.row is not None:
            self.row["buttons"].append(attrs.get("onclick", ""))

    def handle_data(self, data):
        if self.cell is not None and data.strip():
            self.cell.append(data.strip())

    def handle_endtag(self, tag):
        if tag == "thead":
            self.in_head = False
        if tag in ("td", "th", "tr", "tbody", "table"):
            self.cell = None
        if tag in ("tr", "tbody", "table"):
            self.row = None
        if tag in ("tbody", "table"):
            self.body = None


def vsin(body, league, day):
    board = _VsinBoard()
    board.feed(body.decode("utf-8"))
    board.close()
    rows, seen, holds = [], set(), Counter()
    for period, headers, group, position in board.openings:
        if not period or (period == "1H" and league == "NHL"):
            holds["UNSUPPORTED_PERIOD"] += 1
            continue
        buttons = group[position]["buttons"]
        require(len(buttons) == 1, "DETAIL_BUTTON")
        match = re.fullmatch(r"openGameDetail\('([0-9]{8}[A-Z]+[0-9]+)'\)", buttons[0])
        require(match and re.fullmatch(r"[0-9]{8}"+league+r"[0-9]+", match[1]), "GAME_CODE")
        code = match[1]
        require((code, period) not in seen, "DUPLICATE_EVENT")
        seen.add((code, period))
        if code[:8] != day.strftime("%Y%m%d"):
            holds["OTHER_DATE"] += 1
            continue
        books = ["".join(parts) for colspan, parts in headers]
        require(books and len(set(books)) == len(books) and all(books)
                and all(colspan == "3" for colspan, parts in headers), "BOOK_HEADER")
        trio = group[position:position+3]
        require(len(trio) == 3 and "sp-cell-game-road" in trio[1]["classes"]
                and "sp-cell-game-home" in trio[2]["classes"], "SIDE")
        cells = [[" ".join(parts) for parts in r["cells"]] for r in trio]
        require(all(len(r) == 1+3*len(books) for r in cells), "TABLE_WIDTH")
        require(cells[1][0] and cells[2][0] and cells[1][0] != cells[2][0], "TEAM")
        for i, book in enumerate(books):
            values = {}
            for name, row in zip(("opening_display", "away_display", "home_display"), cells):
                triple = row[1+3*i:4+3*i]
                values[name] = dict(zip(("spread", "ml", "total"), [
                    v if any(c.isdigit() for c in v) or v.upper() == "PK" else None for v in triple]))
            if not any(any(z.values()) for z in values.values()):
                holds["EMPTY_PANEL"] += 1
                continue
            rows.append(dict(event_id=code, book=book, period=period, away=cells[1][0],
                             home=cells[2][0], clock_label=cells[0][0], quote_time=None,
                             kind="RAW_DISPLAY_ONLY", **values))
    return dict(rows=rows, holds=dict(holds), page_events=len({x for x, _ in seen}))


def _detail_route(parent):
    return mls.ROUTE + "-" + str(parent["fixture"]["event_id"])


def expected_routes(folder, report, day):
    """Reconstruct the exact MLS detail page set from the immutable public index."""
    expected = {(lg, route) for lg in LEAGUES for route in addresses(lg, day)}
    pages = [x for x in report["pages"] if x["league"] == "MLS"]
    index, = (x for x in pages if x["route"] == mls.ROUTE)
    require(index["url"] == mls.index_url(day) and "index_event" not in index, "MLS_INDEX")
    if index["status"] != "FAILED":
        name = "MLS-" + mls.ROUTE + ".html"
        require(index["file"] == name and index["http"] == 200, "MLS_INDEX_FILE")
        replay = extract((folder/name).read_bytes(), index, "MLS", mls.ROUTE, day)
        for request in replay["detail_requests"]:
            key = _detail_route(request)
            detail, = (x for x in pages if x["route"] == key)
            require(detail["index_event"] == request and detail["url"] == request["fixture"]["url"],
                    "MLS_INDEX_BINDING")
            expected.add(("MLS", key))
    return expected


def extract(body, receipt, league, route, day, events=None):
    if league == "MLS" and "index_event" in receipt:
        require(route == _detail_route(receipt["index_event"]), "MLS_ROUTE")
    else:
        require(receipt["url"] == addresses(league, day)[route], "URL")
    require(receipt["final_url"] == receipt["url"], "REDIRECT")
    require(hashlib.sha256(body).hexdigest() == receipt["sha256"], "CONTENT")
    stamp = receipt["retrieved_utc"]
    instant(stamp)
    if league == "MLS":
        require(receipt["file"] == "MLS-" + route + ".html" and receipt["http"] == 200, "MLS_PAGE_FILE")
        return mls.parse(body, day, receipt)
    if route == "ScoresAndOdds":
        context = receipt["schedule"]
        require(context["url"] == context["final_url"] == sao.urls(league,day)[1], "SCHEDULE_URL")
        require(context["http"] == 200 and events is not None and
                hashlib.sha256(events).hexdigest() == context["sha256"], "SCHEDULE_CONTENT")
        lag = instant(stamp) - instant(context["retrieved_utc"])
        require(dt.timedelta() <= lag <= dt.timedelta(minutes=2), "SCHEDULE_CLOCK")
        return sao.parse(body, events, league, day, stamp)
    if route == "VegasInsider":
        return alt.vegas(body, league, day, stamp)
    if publisher(route) == "BettingPros":
        return bp.parse(body, league, day, stamp, route.split("-", 1)[1])
    require(route == "SportsLine", "PROVIDER")
    opening = sportsline(body, league, day)
    active = alt.current(body, league, day, stamp)
    opening["rows"].extend(active["rows"])
    opening["holds"].update({"CURRENT_" + k: v for k,v in active["holds"].items()})
    return opening


def _fetch(folder, name, details):
    url = details["url"]
    with urlopen(Request(url, headers={"User-Agent": "sports-model-research/1"}), timeout=15) as r:
        details.update(final_url=r.url, http=r.status)
        require(r.status == 200 and r.url == url, "HTTP_STATUS_OR_REDIRECT")
        body = r.read(9000001)
    require(len(body) <= 9000000, "BODY_LIMIT")
    details.update(file=name, sha256=hashlib.sha256(body).hexdigest(),
                   retrieved_utc=dt.datetime.now(dt.timezone.utc).isoformat())
    with (folder/name).open("xb") as f:
        f.write(body)
    return body


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--date", type=dt.date.fromisoformat, required=True, help="Eastern date, current public boards only")
    ap.add_argument("--leagues", choices=LEAGUES, nargs="+", default=list(LEAGUES))
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    pages = []
    for league in dict.fromkeys(args.leagues):
        pending = [(route, url, None) for route,url in addresses(league,args.date).items()]
        while pending:
            route, url, parent = pending.pop(0)
            entry = dict(league=league, provider=publisher(route), route=route, url=url, status="FAILED")
            if parent:
                entry["index_event"] = parent
            pages.append(entry)
            try:
                events = None
                if route == "ScoresAndOdds":
                    entry["schedule"] = dict(url=sao.urls(league,args.date)[1])
                    events = _fetch(args.output, f"{league}-{route}-events.html", entry["schedule"])
                b = _fetch(args.output, f"{league}-{route}.html", entry)
                entry.update(extract(b, entry, league, route, args.date, events))
                entry["status"] = "PARSED" if entry["rows"] else "NO_MATCHED_ROWS"
                if league == "MLS" and route == mls.ROUTE:
                    pending.extend((_detail_route(x),x["fixture"]["url"],x) for x in entry["detail_requests"])
            except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError) as exc:
                entry.update(error=str(exc)[:160], finished=dt.datetime.now(dt.timezone.utc).isoformat())
            print(league, route, entry["status"], len(entry.get("rows", [])), entry.get("error", ""), flush=True)
    report = dict(schema="research.specialist_boards.v2", parsers=parser_hashes(), pages=pages, date_et=args.date.isoformat(),
                  parser_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  approval=False, close_verified=False, forecast_input=False, action_authority=False)
    with (args.output/"report.json").open("x") as out:
        json.dump(report, out, allow_nan=False, sort_keys=True)
    return 2 if any(p["status"] != "PARSED" for p in pages) else 0


if __name__ == "__main__":
    raise SystemExit(main())
