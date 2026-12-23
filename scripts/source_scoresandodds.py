"""Read a public full-game odds grid and bind both rows to the dated event feed."""
from collections import Counter
from html import unescape
import json
import re

if __package__:
    from .source_alt_books import STATUS, ET, _require, _instant, _line, _american, _offer
else:
    from source_alt_books import STATUS, ET, _require, _instant, _line, _american, _offer

_BASE = "https://www.scoresandodds.com/"
_SPORT = {"CBB": "ncaab", "CFB": "ncaaf", "NFL": "nfl", "NBA": "nba"}
_BOOKS = {"bet365", "betmgm", "draftkings", "caesars", "fanduel", "hardrock", "fanatics"}
# Pro boards print the nickname plus an abbreviation, not the city.
_CITY = dict(x.split(":", 1) for x in (
    "CLE:Cleveland|WAS:Washington|CHA:Charlotte|ORL:Orlando|DET:Detroit|ATL:Atlanta|HOU:Houston|"
    "PHI:Philadelphia|SAS:San Antonio|BKN:Brooklyn|CHI:Chicago|MIA:Miami|UTA:Utah|NYK:New York|"
    "POR:Portland|BOS:Boston|MIN:Minnesota|MIL:Milwaukee|TOR:Toronto|MEM:Memphis|OKC:Oklahoma City|"
    "NOP:New Orleans|IND:Indiana|PHX:Phoenix|DAL:Dallas|SAC:Sacramento|DEN:Denver|LAL:Los Angeles|"
    "GSW:Golden State|LAC:Los Angeles|GB:Green Bay|BUF:Buffalo|LA:Los Angeles|SEA:Seattle|"
    "CIN:Cincinnati|TB:Tampa Bay|CAR:Carolina|PIT:Pittsburgh|ARI:Arizona|NO:New Orleans|BAL:Baltimore|"
    "NE:New England|NYJ:New York|TEN:Tennessee|LV:Las Vegas|SF:San Francisco|KC:Kansas City|"
    "JAC:Jacksonville|NYG:New York").split("|"))


def urls(league, day):
    if league not in _SPORT:
        return None
    base = _BASE + _SPORT[league]
    return base + "/odds?date=" + day.isoformat(), base + "?date=" + day.isoformat()


def _one(pattern, text):
    matches = re.findall(pattern, text, re.S)
    _require(len(matches) == 1, "MISSING_OR_AMBIGUOUS_FIELD")
    return matches[0]


def _schedule(events):
    schedule = {}
    for script in re.findall(r'<script type="application/ld\+json">(.*?)</script>', events.decode(), re.S):
        game = json.loads(script)
        if not isinstance(game, dict) or game.get("@type") != "SportsEvent":
            continue
        eid = game["identifier"]
        _require(type(eid) is int and eid > 0 and eid not in schedule, "DUPLICATE_OR_BAD_EVENT")
        schedule[eid] = game
    return schedule


def _grid(raw):
    table = _one(r'<table data-role="sorter" class="odds-table game-table divided">(.*?)</table>', raw.decode())
    header = _one(r"<thead>(.*?)</thead>", table)
    logos = re.findall(r'<th class="book-logo">(.*?)</th>', header, re.S)
    _require(len(re.findall(r'<th\b', header)) == len(logos)+1, "HEADER_SHAPE")
    books = []
    for logo in logos:
        image = _one(r"<img\b[^>]+>", logo)
        name = _one(r'alt="([^"]+)"', image)
        icon = "williamhill" if name == "caesars" else name
        _require(f'/icn-{icon}.png"' in image and name not in books, "BOOK_LOGO")
        books.append(name)
    groups = re.findall(r'<tbody id="odds-table-(\w+)--0"[^>]*>(.*?)</tbody>', table, re.S)
    _require(sorted(m for m, _ in groups) == ["moneyline", "spread", "total"], "MARKET_GROUPS")
    return books, groups


def _team(row, sport, market, width):
    cell = unescape(_one(r'<td class="game-team"[^>]*>.*?</td>', row))
    eid = int(_one(f'data-event="{sport}/([0-9]+)"', cell))
    _require(_one(r'data-market="([^"]+)"', cell) == market, "MARKET_BINDING")
    name = _one(f'<a href="/{sport}/teams/[^"]+" aria-label="([^"]+)"', cell)
    prices = re.findall(r'<td class="game-odds">(.*?)</td>', row, re.S)
    extra = 2 if 'class="game-time"' in row else 1
    _require(len(prices) == width and row.count("</td>") == width+extra, "ROW_WIDTH")
    return eid, name, prices


def _bind(pair, schedule, league, market, width, day, retrieved):
    sport = _SPORT[league]
    aid, away, first = _team(pair[0], sport, market, width)
    hid, home, second = _team(pair[1], sport, market, width)
    _require(aid == hid and aid in schedule and home != away, "EVENT_BINDING")
    _require('class="game-time"' in pair[0] and 'class="game-time"' not in pair[1], "ROW_ORDER")
    game = schedule[aid]
    _require(game["name"] == away + " @ " + home, "TEAM_BINDING")
    href, stamp = _one(r'href="/([^"]+)" data-role="localtime" data-value="([^"]+)"', pair[0])
    start = _instant(stamp)
    _require(game["url"] == _BASE + href and href.startswith(sport+"/")
             and start == _instant(game["startDate"]), "SCHEDULE_CONFLICT")
    _require(start.astimezone(ET).date() == day, "OTHER_DATE")
    _require(game.get("eventStatus") == STATUS and _instant(retrieved) < start, "NOT_CONFIRMED_PRESTART")
    event = dict(event_id=aid, label=game["name"], status=STATUS, provider_status=STATUS,
                 timestamp_captured=retrieved, start=stamp)
    for side, label in (("home", home), ("away", away)):
        team = game[side+"Team"]
        _require(team["sport"] == sport.upper() and team["@type"] == "SportsTeam", "TEAM_SPORT")
        abbr, nick = team["name"].split(" ", 1)
        _require(abbr and nick.strip(), "TEAM_NAME")
        if league in ("NBA", "NFL"):
            _require(label == nick, "NICKNAME")
            label = "Indianapolis" if (league, abbr) == ("NFL", "IND") else _CITY[abbr]
        event[side] = label + " " + nick
    return event, first, second


def _price_pair(event, book, market, a, b):
    sides = ("over", "under") if market == "total" else ("away", "home")
    prices, lines = {}, {}
    for side, cell in zip(sides, (a, b)):
        _require("sao-qs-web-live" not in cell and "disabled" not in cell, "LIVE_OR_DISABLED")
        if market == "moneyline":
            prices[side] = _american(_one(r'class="data-moneyline">([^<]+)<', cell).strip())
        else:
            value = _one(r'class="data-value">([^<]+)<', cell).strip()
            if market == "total":
                _require(value.startswith(side[0]), "TOTAL_DIRECTION")
                value = value[1:]
            lines[side] = _line(value)
            prices[side] = _american(_one(r'class="data-odds">([^<]+)<', cell).strip())
    return _offer(event, book, market, prices, lines)


def parse(raw: bytes, events: bytes, league, day, retrieved):
    _require(league in _SPORT, "UNSUPPORTED_LEAGUE")
    _instant(retrieved)
    schedule = _schedule(events)
    # A dated empty page has no grid. Require both exact league/date documents
    # and explicit empty-state text. This says nothing about league eligibility.
    marker = b'<div class="module-body blank-slate"> <h3>There are no games scheduled today.'
    if any(marker in blob for blob in (raw, events)):
        import urllib.parse
        for blob, url in zip((raw,events),urls(league,day)):
            identity = urllib.parse.urlsplit(url)
            expected = identity.path + "?" + identity.query
            _require(re.findall(r'<meta property="og:url" content="([^"]+)"',blob.decode()) == [expected]
                     and blob.count(marker) == 1 and b'SportsEvent' not in blob
                     and not schedule,
                     "INCONSISTENT_EMPTY_BOARD")
        table = _one(r'<table data-role="sorter" class="odds-table game-table ">(.*?)</table>', raw.decode())
        empty = re.findall(r'<tbody id="odds-table-(\w+)--0"[^>]*>\s*</tbody>', table)
        _require(empty == ["spread","total","moneyline"] and table.count("<tbody") == 3
                 and "<td" not in table and raw.count(b'class="odds-table game-table') == 1
                 and b'class="odds-table game-table' not in events, "INCONSISTENT_EMPTY_GRID")
        return dict(rows=[], holds={"EXPLICIT_EMPTY_BOARD":1}, page_events=0)
    books, groups = _grid(raw)
    rows, holds = [], Counter()
    for market, body in groups:
        grid = re.findall(r'<tr>(.*?)</tr>', body, re.S)
        _require(len(grid) % 2 == 0 and len(grid) == body.count("</tr>"), "ROW_COUNT")
        seen = set()
        for pos in range(0, len(grid), 2):
            try:
                event, first, second = _bind(grid[pos:pos+2], schedule, league, market, len(books), day, retrieved)
            except (ValueError, KeyError, TypeError) as exc:
                holds[str(exc)] += 1
                continue
            _require(event["event_id"] not in seen, "DUPLICATE_MARKET")
            seen.add(event["event_id"])
            for book, a, b in zip(books, first, second):
                if book in _BOOKS:
                    try:
                        rows.append(_price_pair(event, book, market, a, b))
                    except (TypeError, ValueError):
                        holds["INCOMPLETE_OR_INVALID_PAIR"] += 1
    return dict(rows=rows, holds=dict(holds), page_events=len(schedule))
