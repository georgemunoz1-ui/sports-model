"""Secondary current board collectors. Pre-start observations, never executable or closing lines.

Call current() on the previously captured SportsLine response and vegas() on the
VegasInsider league board. Both return the specialist stage schema. The caller
retains the raw source, receipt clock, URLs and digest. No new requests here.
"""
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import math
import re
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
VEGAS_SLUGS = {"CFB": "college-football", "CBB": "college-basketball",
               **{k: k.lower() for k in ("NFL", "NBA", "NHL", "MLB", "WNBA")}}
STATUS = "https://schema.org/EventScheduled"
_BOOKS = {"draftkings": ("30", "DraftKings"), "fanduel": ("35", "FanDuel"),
          "caesars": ("33", "WilliamHillNewJersey"), "mgm": ("34", "MGM"),
          "bet365": ("39", "Bet365.US.NJ")}
_MARKETS = {"moneyline": "MONEY_LINE", "spread": "POINT_SPREAD", "total": "OVER_UNDER"}


def vegas_url(league):
    return f"https://www.vegasinsider.com/{VEGAS_SLUGS[league]}/odds/las-vegas/"


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _instant(value):
    _require(isinstance(value, str), "CLOCK")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    _require(stamp.utcoffset() is not None, "NAIVE_CLOCK")
    return stamp.astimezone(timezone.utc)


def _american(raw):
    if isinstance(raw, str) and raw.lower() == "even":
        return 100
    _require(re.fullmatch(r"[+-]\d{3,7}", str(raw)) and abs(int(raw)) >= 100, "BAD_PRICE")
    return int(raw)


def _line(raw):
    if raw == "PK":
        return 0.0
    _require(type(raw) in (int, float, str) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", str(raw)), "BAD_LINE")
    x = float(raw)
    _require(math.isfinite(x) and (x * 2) % 1 == 0, "NOT_FULL_OR_HALF")
    return x


def _offer(event, book, market, prices, lines):
    if market == "spread":
        _require(lines["away"] == -lines["home"], "UNPAIRED_HANDICAP")
    if market == "total":
        _require(lines["over"] == lines["under"] > 0, "UNPAIRED_TOTAL")
    return dict(**event, book=book, market=market, lines=lines, american=prices,
                period="FG", quote_time=None, kind="PRESTART_RETRIEVAL_ONLY")


def _objects(text, key):
    objects = {}
    for match in re.finditer(r'\{"__typename":"' + key + '"', text):
        obj, _ = json.JSONDecoder().raw_decode(text, match.start())
        key_id = str(obj["id"])
        _require(key_id.isdigit() and int(key_id) > 0, "INVALID_ID")
        _require(objects.setdefault(key_id, obj) == obj, "CONFLICTING_ID")
    return objects


def _sportsline_event(g, teams, league, start, retrieved):
    # Both denormalized team slots and normalized references must agree. Verify
    # the event's own dated AWAY@HOME label independently of side-specific odds.
    event = dict(event_id=g["id"], label=g["abbr"], start=g["scheduledTime"],
                 status=g["competitionStatus"], provider_status=g["competitionStatus"],
                 timestamp_captured=retrieved)
    abbr = []
    for side in ("away", "home"):
        key = str(g[side+"TeamId"])
        _require(g[side+"Team"]["__ref"] == "CompetitionDTOTeam:"+key and key in teams, "TEAM_REF")
        team = teams[key]
        _require(team["league"] == league and not team.get("deleted"), "TEAM_LEAGUE")
        _require(all(isinstance(team[x], str) and team[x].strip() for x in ("location", "nickName", "abbr")),
                 "TEAM_NAME")
        event[side] = team["location"]+" "+team["nickName"]
        event[side+"_id"] = g[side+"TeamId"]
        abbr.append(team["abbr"])
    _require(len(set(abbr)) == 2 and event["home"] != event["away"], "DUPLICATE_TEAM")
    expected = league + start.astimezone(ET).strftime("_%Y%m%d_") + "@".join(abbr)
    _require(g["abbr"] == expected, "EVENT_LABEL")
    return event


def _sportsline_pair(event, book, market, sides):
    wanted = ("over", "under") if market == "total" else ("home", "away")
    _require(isinstance(sides, dict) and set(sides) == set(wanted), "SIDE_SET")
    prices, lines = {}, {}
    explicit = []
    for side in wanted:
        item = sides[side]
        _require(isinstance(item, dict) and item.get("enabled") is True and item["source"] == "MARKET",
                 "DISABLED_OR_UNAVAILABLE")
        _require((str(item["bookId"]), item["bookName"]) == _BOOKS[book], "BOOK_IDENTITY")
        _require(item["side"] == side.upper() and item["type"] == _MARKETS[market], "SIDE_OR_TYPE")
        _require(item.get("timestamp") is None, "UNKNOWN_PRICE_CLOCK_SCHEMA")
        if market != "total":
            explicit.append(item.get("teamId") is not None)
            if explicit[-1]:
                _require(str(item["teamId"]) == str(event[side+"_id"]), "TEAM_MISMATCH")
        prices[side] = _american(item["outcomeOdds"])
        if market != "moneyline":
            lines[side] = _line(item["value"])
        else:
            _require(item.get("value") in ("--", None), "ML_WITH_LINE")
    _require(len(set(explicit)) <= 1, "PARTIAL_TEAM_IDS")
    row = _offer(event, book, market, prices, lines)
    row["team_binding"] = "EXPLICIT_IDS" if any(explicit) else "EVENT_REFS_AND_DATED_LABEL"
    row["provider_book_id"], row["provider_book_name"] = _BOOKS[book]
    return row


def current(raw: bytes, league: str, day, retrieved: str):
    """Parse SportsLine CURRENT prices only. No opener substitution or mixed pairs."""
    cutoff = _instant(retrieved)
    expected = {"CFB": "NCAAF", "CBB": "NCAAB"}.get(league, league)
    _require(expected in {"NCAAF", "NCAAB", "NBA", "NFL", "NHL"}, "UNSUPPORTED_LEAGUE")
    text = raw.decode().replace('\\"', '"')
    teams, games = _objects(text, "CompetitionDTOTeam"), _objects(text, "OddsCompetitionDTO")
    rows, holds = [], Counter()
    for g in games.values():
        _require(g["league"] == expected, "LEAGUE")
        start = _instant(g["scheduledTime"])
        if start.astimezone(ET).date() != day:
            holds["OTHER_DATE"] += 1
            continue
        if g.get("deleted") or g.get("competitionStatus") != "SCHEDULED" or cutoff >= start:
            holds["NOT_CONFIRMED_PRESTART"] += 1
            continue
        try:
            event = _sportsline_event(g, teams, expected, start, retrieved)
        except (KeyError, ValueError, TypeError) as exc:
            holds[str(exc)] += 1
            continue
        for book, markets in (g.get("sportsBookOdds") or {}).items():
            if book not in _BOOKS or not isinstance(markets, dict):
                continue
            for market in _MARKETS:
                try:
                    rows.append(_sportsline_pair(event, book, market, markets.get(market)))
                except (ValueError, KeyError, TypeError) as exc:
                    holds[str(exc)] += 1
    return dict(rows=rows, holds=dict(holds), page_events=len(games))


class _VegasPage(HTMLParser):
    """Keep only typed bookmaker fields. Ignore logos, links and predictions elsewhere."""

    def __init__(self):
        super().__init__()
        self.events, self.markets = {}, {}
        self.table = False
        self.full_depth = 0
        self.header = []
        self.market = self.row = self.cell = self.field = self.script = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "").split()
        if tag == "script" and a.get("type") == "application/ld+json":
            self.script = []
        if tag == "div":
            if self.full_depth:
                self.full_depth += 1
            elif a.get("id") == "full" and "matchup-odds-table-period-full" in cls:
                self.full_depth = 1
        if tag == "table" and "odds-table" in cls and self.full_depth:
            _require(not self.table and not self.markets, "MULTIPLE_TABLES")
            self.table = True
        if not self.table:
            return
        if tag == "tbody":
            m = re.fullmatch(r"odds-table-(spread|moneyline|total)--0", a.get("id", ""))
            _require(m and m[1] not in self.markets, "MARKET_SECTION")
            self.market = self.markets[m[1]] = []
        elif tag == "tr" and self.market is not None:
            self.row = []
            self.market.append(self.row)
        elif tag == "th" and "book-pinup" in cls:
            self.cell = {"label": []}
            self.header.append(self.cell)
        elif tag in ("td", "th") and self.row is not None:
            self.cell = dict(classes=cls, content=a.get("data-content"), label=[])
            self.row.append(self.cell)
        elif self.cell is not None:
            if tag == "img" and a.get("alt"):
                _require("alt" not in self.cell, "MULTIPLE_LOGOS")
                self.cell["alt"] = a["alt"]
            if "team-name" in cls:
                self.cell.update(abbr=a.get("data-abbr"), team=a.get("aria-label"))
            if a.get("data-role") == "localtime":
                _require("start" not in self.cell, "MULTIPLE_START_CLOCKS")
                self.cell["start"] = a["data-value"]
            for name in ("data-value", "data-odds", "data-moneyline"):
                if name in cls:
                    self.field = name
                    self.cell.setdefault(name, [])

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)
        if self.cell is not None and data.strip():
            self.cell[self.field or "label"].append(data.strip())

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            raw = "".join(self.script)
            self.script = None
            if "SportsEvent" in raw:
                event = json.loads(raw)
                if isinstance(event, dict) and event.get("@type") == "SportsEvent":
                    eid = str(event["identifier"])
                    _require(eid.isdigit() and eid not in self.events, "DUPLICATE_EVENT")
                    self.events[eid] = event
        if tag in ("span", "small", "td", "th"):
            self.field = None
        if tag in ("td", "th"):
            self.cell = None
        if tag == "tr":
            self.row = None
        if tag == "tbody":
            self.market = None
        if tag == "table":
            self.table = False
        if tag == "div" and self.full_depth:
            self.full_depth -= 1


def _vegas_team(cell, source, league):
    _require("game-team" in cell["classes"] and source["sport"] == VEGAS_SLUGS[league].upper(),
             "TEAM_OR_LEAGUE")
    code, mascot = source["name"].split(" ", 1)
    _require(cell["abbr"] == code and cell["alt"].endswith(" "+mascot), "TEAM_ORIENTATION")
    return cell["alt"]


def _vegas_event(page, league, day, received, retrieved, header, away, home):
    clock = header[0]
    match = re.fullmatch(r'\[content path="/'+VEGAS_SLUGS[league]+r'/events/(\d+)/odds/"\]', clock["content"])
    _require(match and match[1] in page.events, "EVENT_ID")
    eid = match[1]
    meta = page.events[eid]
    _require("start" in clock and not clock["label"], "NO_CLEAN_SCHEDULE_CLOCK")
    start = _instant(clock["start"])
    _require(_instant(meta["startDate"]) == start, "START_MISMATCH")
    _require(start.astimezone(ET).date() == day, "OTHER_DATE")
    _require(meta.get("eventStatus") == STATUS and received < start, "NOT_CONFIRMED_PRESTART")
    away_name = _vegas_team(away[0], meta["awayTeam"], league)
    home_name = _vegas_team(home[0], meta["homeTeam"], league)
    _require(away_name != home_name and meta["name"] == away[0]["team"]+" @ "+home[0]["team"],
             "TEAM_PAIR")
    return dict(event_id=eid, label=meta["name"], home=home_name, away=away_name,
                start=clock["start"], timestamp_captured=retrieved,
                status=STATUS, provider_status=STATUS)


def _vegas_pair(event, book, market, away, home):
    prices, lines = {}, {}
    for team, cell in (("away", away), ("home", home)):
        _require("game-odds" in cell["classes"], "PRICE_COLUMN")
        if market == "moneyline":
            price, = cell["data-moneyline"]
            prices[team] = _american(price)
            continue
        line, = cell["data-value"]
        price, = cell["data-odds"]
        if market == "total":
            side = "over" if team == "away" else "under"
            _require(line[0].lower() == side[0], "TOTAL_ORIENTATION")
            line = line[1:]
        else:
            side = team
        prices[side] = _american(price)
        lines[side] = _line(line)
    return _offer(event, book, market, prices, lines)


def vegas(raw: bytes, league: str, day, retrieved: str):
    """Bind public Vegas Insider game rows to same-response scheduled SportsEvent metadata."""
    _require(league in VEGAS_SLUGS, "UNSUPPORTED_LEAGUE")
    received = _instant(retrieved)
    page = _VegasPage()
    page.feed(raw.decode())
    page.close()
    _require(set(page.markets) == set(_MARKETS), "NO_FULL_GAME_BOARD")
    columns = ["".join(c["label"]).lower() for c in page.header]
    _require(columns[0:1] == ["open"] and columns[-2:] == ["consensus", ""] and
             len(columns) == len(set(columns)), "BOOK_HEADER")
    rows, seen, holds = [], set(), Counter()
    for market, table in page.markets.items():
        _require(len(table) % 4 == 0, "ROW_COUNT")
        for i in range(0, len(table), 4):
            header, away, home, footer = table[i:i+4]
            try:
                _require(len(header) == len(columns) and len(away) == len(home) == len(header)+1,
                         "COLUMN_COUNT")
                _require("game-time" in header[0]["classes"] and "game-links" in footer[0]["classes"],
                         "ROW_ROLE")
                _require("".join(header[1]["label"]).lower() == "open" and
                         [cell["alt"].lower() for cell in header[2:]] == columns[1:-1], "BOOK_ORDER")
                event = _vegas_event(page, league, day, received, retrieved, header, away, home)
            except (KeyError, ValueError, TypeError, IndexError) as exc:
                holds[str(exc)] += 1
                continue
            key = (event["event_id"], market)
            _require(key not in seen, "DUPLICATE_EVENT_MARKET")
            seen.add(key)
            for j, book in enumerate(columns, 1):
                if book not in {"bet365", "betmgm", "draftkings", "caesars", "fanduel", "hardrock", "fanatics"}:
                    continue
                try:
                    rows.append(_vegas_pair(event, book, market, away[j], home[j]))
                except (KeyError, IndexError, ValueError, TypeError):
                    holds["INCOMPLETE_OR_INVALID_PRICE_SET"] += 1
    return dict(rows=rows, holds=dict(holds), page_events=len(page.events))
