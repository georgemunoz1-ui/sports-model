"""BettingPros public HTML. Use only the embedded board, never picks or implied prices.

A board can contain fewer offers than events. NFL and NCAAF may return a week
even for a dated URL. Filter on each actual start in America/New_York.
"""
from collections import Counter
from datetime import date, datetime, timezone
import json
import re

if __package__:
    from .source_alt_books import ET, _instant, _line, _offer, _require
else:
    from source_alt_books import ET, _instant, _line, _offer, _require

_SPORTS = {"CFB": "NCAAF", "CBB": "NCAAB"}
_MARKETS = ("spread", "total", "moneyline")
_IDS = {"NFL": (3, 2, 1), "NBA": (129, 128, 127), "NHL": (195, 194, 193),
        "CFB": (200, 199, 198), "CBB": (226, 225, 224),
        "MLB": (176, 175, 122), "WNBA": (373, 372, 371)}
_BOOKS = {2: "Pinnacle", 10: "FanDuel", 12: "DraftKings", 13: "Caesars",
          14: "Fanatics", 18: "BetRivers", 19: "BetMGM", 24: "bet365",
          33: "theScore Bet", 49: "Hard Rock"}


def _slug(league, market):
    return {"NHL": "puck-line", "MLB": "run-line"}.get(league, market) if market == "spread" else market


def urls(league: str, day: date) -> dict:
    if league not in _IDS:
        return {}
    base = f"https://www.bettingpros.com/{_SPORTS.get(league, league).lower()}/odds/"
    return {"BettingPros-" + m: f"{base}{_slug(league,m)}/?date={day.isoformat()}" for m in _MARKETS}


def _board(raw):
    found = []
    for text in re.findall(r'<script\b[^>]*\btype="application/json"[^>]*>(.*?)</script>',
                           raw.decode("utf-8"), re.S):
        if '"offers"' in text and '"events"' in text:
            block = json.loads(text)
            if isinstance(block, dict) and {"offers", "markets", "events", "books"} <= block.keys():
                found.append(block)
    _require(len(found) == 1, "MISSING_OR_AMBIGUOUS_BOARD")
    return found[0]


def _participants(participants):
    _require(len(participants) == 2, "NOT_TWO_TEAMS")
    teams = {}
    for participant in participants:
        key = participant["id"]
        team = participant["team"]
        city, name = team["city"], participant["name"]
        _require(all(isinstance(s, str) and s.strip() for s in (key, city, name))
                 and team["abbreviation"] == key and key not in teams, "TEAM_BINDING")
        teams[key] = city + " " + name
    _require(len(set(teams.values())) == 2, "DUPLICATE_TEAM")
    return teams


def _event(game, offer, sport, day, retrieved, capture):
    _require(game["sport"] == sport, "EVENT_SPORT")
    start = datetime.strptime(game["scheduled"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    _require(start.astimezone(ET).date() == day, "OTHER_DATE")
    _require(game.get("status") == "scheduled" and capture < start, "NOT_CONFIRMED_PRESTART")
    teams = _participants(game["participants"])
    home, away = game["home"], game["visitor"]
    _require(teams == _participants(offer["participants"]) and set(teams) == {home, away},
             "OFFER_TEAMS")
    return dict(event_id=game["id"], label=teams[away] + " @ " + teams[home],
                home=teams[home], away=teams[away], home_id=home, away_id=away,
                start=start.strftime("%Y-%m-%dT%H:%M:%SZ"), status=game["status"],
                provider_status=game["status"], timestamp_captured=retrieved)


def _sides(offer, event, market):
    by_team = {event["home_id"]: "home", event["away_id"]: "away"}
    _require(len(offer["selections"]) == 2 and offer["active"] is True
             and all(offer.get(x) is None for x in ("player_id", "team_id", "opponent_id")),
             "NOT_ACTIVE_GAME_PAIR")
    sides = {}
    for sel in offer["selections"]:
        _require(sel["active"] is True, "INACTIVE_SIDE")
        if market == "total":
            side = sel["selection"]
            _require(sel["participant"] is None and side in ("over", "under"), "TOTAL_SIDE")
        else:
            key = sel["participant"]
            _require(key in by_team and sel["selection"] == "" and sel["short_label"] == key, "TEAM_SIDE")
            side = by_team[key]
        _require(side not in sides, "DUPLICATE_SIDE")
        books = {}
        for item in sel["books"]:
            key = item["id"]
            if type(key) is int and key in _BOOKS:
                _require(key not in books, "DUPLICATE_BOOK")
                books[key] = item["lines"]
        sides[side] = books
    return sides


def _pair(event, sides, book, market, names):
    _require(names.get(book) == [_BOOKS[book]], "BOOK_IDENTITY")
    prices, lines, labels = {}, {}, {}
    for side, books in sides.items():
        _require(book in books, "ONE_SIDED")
        mains = [x for x in books[book] if x["main"] is True]
        _require(len(mains) == 1, "NO_UNIQUE_MAIN")
        entry = mains[0]
        _require(entry["active"] is True and entry["is_off"] is False, "OFF_BOARD")
        _require(entry["id"].startswith(str(book) + "_"), "LINE_BOOK")
        cost = entry["cost"]
        _require(type(cost) is int and 100 <= abs(cost) < 10000000, "PRICE")
        prices[side] = cost
        if market == "moneyline":
            # The provider uses 1 as the moneyline sentinel, never as a handicap.
            _require(type(entry["line"]) in (int, float) and entry["line"] == 1, "ML_LINE")
        else:
            lines[side] = _line(entry["line"])
        labels[side] = entry.get("updated")
        _require(labels[side] is None or isinstance(labels[side], str), "BAD_UPDATE_LABEL")
    row = _offer(event, _BOOKS[book], market, prices, lines)
    row.update(provider_book_id=book, provider_book_name=_BOOKS[book], side_update_labels=labels)
    return row


def parse(raw: bytes, league: str, day: date, retrieved: str, market: str) -> dict:
    """Return complete book pairs, hold counts and the number of events carried by the page."""
    _require(league in _IDS and market in _MARKETS, "UNKNOWN_LEAGUE_OR_MARKET")
    capture = _instant(retrieved)
    page = _board(raw)
    sport = _SPORTS.get(league, league)
    params = page["events"]["_parameters"]
    _require(page["sport"] == params["sport"] == sport, "LEAGUE")
    weekly = league in ("NFL", "CFB") and params.get("week") and params.get("date") is None
    _require(weekly or params.get("date") == day.isoformat(), "BOARD_DATE")
    mid = _IDS[league][_MARKETS.index(market)]
    matching = [m for m in page["markets"] if m["id"] == mid]
    _require(len(matching) == 1 and matching[0]["sport"] == sport and matching[0]["period"] == "game"
             and matching[0]["category"] == "game-odds" and matching[0]["active"] is True
             and matching[0]["slug"] == _slug(league, market), "MARKET_SCHEMA")
    games, names = {}, {}
    for g in page["events"]["events"]:
        _require(type(g["id"]) is int and g["id"] > 0 and g["id"] not in games, "EVENT_ID")
        games[g["id"]] = g
    for book in page["books"]:
        if type(book["id"]) is int and book["id"] in _BOOKS:
            names.setdefault(book["id"], []).append(book["display_name"])
    offers = page["offers"]
    counts = Counter(o.get("event_id") for o in offers)
    rows, holds = [], Counter()
    if (page.get("offersPagination") or {}).get("total_items", 0) > len(offers):
        holds["PARTIAL_PAGE"] += 1
    for offer in offers:
        try:
            eid = offer["event_id"]
            _require(type(eid) is int and eid in games and counts[eid] == 1, "UNBOUND_OR_DUPLICATE_EVENT")
            _require(type(offer["market_id"]) is int and offer["market_id"] == mid, "OFFER_MARKET")
            event = _event(games[eid], offer, sport, day, retrieved, capture)
            sides = _sides(offer, event, market)
            books = sorted(set().union(*sides.values()))
            _require(books, "NO_APPROVED_BOOK")
        except (ValueError, KeyError, TypeError) as exc:
            holds[str(exc)] += 1
            continue
        for book in books:
            try:
                rows.append(_pair(event, sides, book, market, names))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                holds[str(exc)] += 1
    return dict(rows=rows, holds=dict(holds), page_events=len(games))
