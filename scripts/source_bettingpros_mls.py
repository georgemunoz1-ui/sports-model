"""Public MLS matchups. Three-way regulation moneylines and paired game totals.

The soccer index lists events across competitions, but usually embeds offers
for only the first five fixtures. Read public detail links for missing MLS
markets only. Never count post-start prices or a three-way spread as ATS.
"""
from collections import Counter
from datetime import datetime, timezone, timedelta
import json
import re

from scripts.source_alt_books import ET, _instant, _require
from scripts.source_bettingpros import _BOOKS, _pair

ROOT = "https://www.bettingpros.com"
ROUTE = "BettingPros-mls"
MARKETS = {242: "moneyline", 243: "total"}


def index_url(day):
    return ROOT + "/soccer/matchups/?date=" + day.isoformat()


def _page(body, day, overview):
    # Decode the JSON data fields only. No execution of publisher scripts.
    text, = re.findall(r"<script>\s*let bp_matchup = \{(.*?)\};\s*</script>", body.decode(), re.S)
    fields = {}
    for name in ("events", "offers", "books", "game_markets", "is_overview", "detail_date", "sport_settings"):
        value, = re.findall(r"^\s*" + name + r": (.+),\s*$", text, re.M)
        fields[name] = json.loads(value)
    _require(fields["is_overview"] is overview and fields["sport_settings"]["sport"] == "SOCCER"
             and re.findall(r"^\s*sport: '([^']+)',", text, re.M) == ["SOCCER"], "SOCCER_BOARD")
    if overview:
        _require(re.findall(r"^\s*date: '([^']+)',", text, re.M) == [day.isoformat()]
                 and fields["detail_date"] is None, "SOCCER_DATE")
    else:
        _require(fields["detail_date"] == day.strftime("%m/%d/%Y") and len(fields["events"]) == 1,
                 "MLS_DETAIL_DATE")
    _require(all(isinstance(fields[k], list) for k in ("events","offers","books","game_markets")), "SOCCER_PAGE")
    if fields["events"] or fields["offers"]:
        for mid, slug in MARKETS.items():
            market, = (m for m in fields["game_markets"] if m["id"] == mid)
            _require(market["slug"] == slug and market["category"] == "game-odds" and market["active"] is True
                     and market["sport"] == "SOCCER" and market["period"] == "game", "MLS_MARKET")
    return fields


def _clubs(page):
    mls, = (c for c in page["sport_settings"]["competitions"] if c["comp_id"] == 128)
    clubs = {str(c["id"]):c["name"] for c in mls["participants"]}
    _require(mls["name"] == "MLS" and len(clubs) == len(mls["participants"]) == len(set(clubs.values())) == 30,
             "MLS_ROSTER")
    return clubs


def _fixture(g, clubs, day):
    start = datetime.strptime(g["scheduled"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    home, away = g["home"], g["visitor"]
    _require(g["sport"] == "SOCCER" and g["comp_id"] == 128 and g["comp_name"] == "MLS"
             and start.astimezone(ET).date() == day, "MLS_FIXTURE")
    _require(home != away and len(g["participants"]) == 2
             and {p["id"]:p["name"] for p in g["participants"]} == {home:clubs[home],away:clubs[away]},
             "MLS_PARTICIPANTS")
    link = g["link"]
    _require(re.fullmatch(r"/soccer/matchups/[a-z0-9-]+-vs-[a-z0-9-]+/(?:\?date=" + day.isoformat() + r")?",link),
             "MLS_DETAIL_LINK")
    return dict(event_id=g["id"], home_id=home, away_id=away, home=clubs[home], away=clubs[away],
                start=start.strftime("%Y-%m-%dT%H:%M:%SZ"), url=ROOT+link)


def _sides(offer, game, market):
    teams = {p["id"]:p for p in game["participants"]}
    # Full-game totals may carry an empty participant array. The unique
    # same-page event ID and competition still bind both sides to the game.
    members = offer["participants"]
    _require(offer["active"] is True and offer["comp_id"] == 128
             and ((market == "total" and members == [])
                  or (len(members) == 2 and {p["id"]:p for p in members} == teams))
             and all(offer.get(k) is None for k in ("player_id","team_id","opponent_id")), "MLS_OFFER_IDENTITY")
    sides = {}
    for item in offer["selections"]:
        _require(item["active"] is True, "INACTIVE_SIDE")
        pid = item["participant"]
        if pid is None:
            side = item["selection"]
            _require(side in ({"draw"} if market == "moneyline" else {"over","under"})
                     and item["label"] == item["short_label"] == side.title(), "MLS_SIDE")
        else:
            _require(market == "moneyline" and item["selection"] == "" and item["label"] == teams[pid]["name"]
                     and item["short_label"] == teams[pid]["team"]["abbreviation"], "MLS_CLUB_SIDE")
            side = "home" if pid == game["home"] else "away"
        _require(side not in sides, "DUPLICATE_SIDE")
        sides[side] = {}
        for b in item["books"]:
            key = b["id"]
            if type(key) is int and key in _BOOKS:
                _require(key not in sides[side], "DUPLICATE_BOOK")
                sides[side][key] = b["lines"]
    expected = {"home","draw","away"} if market == "moneyline" else {"over","under"}
    _require(set(sides) == expected, "INCOMPLETE_SIDE_SET")
    return sides


def parse(body, day, receipt):
    parent = receipt.get("index_event")
    captured = _instant(receipt["retrieved_utc"])
    page = _page(body, day, parent is None)
    clubs = _clubs(page)
    games, fixtures, books = {}, {}, {}
    for game in page["events"]:
        eid = game["id"]
        _require(type(eid) is int and eid > 0 and eid not in games, "MLS_EVENT_ID")
        games[eid] = game
        if game["comp_id"] == 128 or game.get("comp_name") == "MLS":
            fixtures[eid] = _fixture(game,clubs,day)
    _require(len(fixtures) <= 15, "MLS_DAY_SCOPE")
    if parent is not None:
        _require(fixtures == {parent["fixture"]["event_id"]:parent["fixture"]}
                 and receipt["url"] == parent["fixture"]["url"]
                 and timedelta(0) <= captured - _instant(parent["captured"]) <= timedelta(minutes=5),
                 "MLS_DETAIL_BINDING")
    for book in page["books"]:
        if type(book["id"]) is int and book["id"] in _BOOKS:
            books.setdefault(book["id"], []).append(book["display_name"])
    counts = Counter((o["event_id"],o["market_id"]) for o in page["offers"])
    rows, requests, holds, retrospective = [], [], Counter(), Counter()
    for eid, fixture in fixtures.items():
        game = games[eid]
        start = _instant(fixture["start"])
        pregame = game["status"] == "not_started" and not game.get("results") and captured < start
        after = game["status"] == "closed" and captured >= start
        if not pregame:
            holds["NOT_CONFIRMED_PRESTART"] += 1
        if not (pregame or after):
            continue
        event = {k:v for k,v in fixture.items() if k != "url"}
        event.update(provider_status=game["status"], status=game["status"],timestamp_captured=receipt["retrieved_utc"])
        wanted = set(parent["markets"] if parent else MARKETS.values())
        found = set()
        for offer in page["offers"]:
            mid = offer["market_id"]
            if offer["event_id"] != eid or mid not in MARKETS or MARKETS[mid] not in wanted:
                continue
            market = MARKETS[mid]
            found.add(market)
            try:
                _require(type(offer["event_id"]) is int and type(mid) is int
                         and counts[eid,mid] == 1, "MLS_DUPLICATE_OR_INVALID_MARKET")
                sides = _sides(offer,game,market)
                operators = sorted(set().union(*sides.values()))
                _require(operators, "NO_APPROVED_BOOK")
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                holds[str(exc)] += 1
                continue
            for book in operators:
                try:
                    row = _pair(event,sides,book,market,books)
                    if pregame:
                        rows.append(row)
                    else:
                        retrospective[market] += 1
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    holds[str(exc)] += 1
        if pregame and wanted - found:
            if parent is None:
                requests.append(dict(fixture=fixture, markets=sorted(wanted-found),
                                     captured=receipt["retrieved_utc"], sha256=receipt["sha256"]))
            else:
                holds["MLS_NO_POSTED_OFFER"] += len(wanted-found)
    return dict(rows=rows, holds=dict(holds), page_events=len(fixtures), fixtures=list(fixtures.values()),
                detail_requests=requests, post_start_format_only=dict(retrospective),
                spread_status="NO_TWO_WAY_HANDICAP", publication_time_verified=False)
