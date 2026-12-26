"""Independent schedule adapters. Keep provider IDs separate and unknown venues null."""
import csv
from datetime import datetime, timezone
import io
import json
import re
from zoneinfo import ZoneInfo

from scripts.check_training_capture import instant, require

ET = ZoneInfo("America/New_York")


def endpoint(league, day):
    return {
        "NBA": ("NBA.com", f"https://www.nba.com/games?date={day}"),
        "CBB": ("NCAA-mirror", f"https://ncaa-api.henrygd.me/scoreboard/basketball-men/d1/{day:%Y/%m/%d}"),
        "NFL": ("nflverse", "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"),
    }[league]


def nba(raw, day, decode):
    tag, = re.findall(rb'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    page = decode(tag)["props"]["pageProps"]
    feed = page["gameCardFeed"]
    require(page["selectedDate"] == str(day) and page["hasError"] is False and
            not feed.get("nextPageToken") and isinstance(feed["modules"], list), "NBA_PAGE")
    for module in feed["modules"]:
        for card in module.get("cards", []):
            game = card.get("cardData", {})
            if "gameId" not in game:
                continue
            h, a = game["homeTeam"], game["awayTeam"]
            status = game["gameStatus"]
            require(game["leagueId"] == "00" and re.fullmatch("[0-9]{10}", game["gameId"]) and
                    type(status) is int and status in (1, 2, 3), "NBA_GAME")
            label = game["gameStatusText"].strip().lower()
            require(not any(x in label for x in ("postpon", "cancel", "suspend", "tbd")) and
                    label.startswith("final") == (status == 3), "NBA_STATUS")
            yield (game["gameId"], instant(game["gameTimeUtc"]), str(h["teamId"]), str(a["teamId"]),
                   None, {1:"SCHEDULED", 2:"IN_PROGRESS", 3:"FINAL"}[status], h.get("score"), a.get("score"))


def college(raw, day, decode):
    doc = decode(raw)
    require(isinstance(doc["games"], list) and doc["updated_at"] and doc["inputMD5Sum"], "NCAA_PAGE")
    for item in doc["games"]:
        g = item["game"]
        require(g["startDate"] == day.strftime("%m/%d/%Y") and g["gameID"].isdigit(), "NCAA_DATE")
        tip = datetime.fromtimestamp(int(g["startTimeEpoch"]), timezone.utc)
        h, a = g["home"], g["away"]
        status = {"pre":"SCHEDULED", "live":"IN_PROGRESS", "final":"FINAL"}[g["gameState"]]
        yield (g["gameID"], tip, h["names"]["seo"], a["names"]["seo"], None,
               status, h.get("score"), a.get("score"))


def football(raw, day, decode):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), "NFL_HEADER")
    for r in reader:
        if r["gameday"] != str(day):
            continue
        require(r["game_id"] == "_".join((r["season"], r["week"].zfill(2), r["away_team"], r["home_team"]))
                and r["location"] in ("Home", "Neutral"), "NFL_IDENTITY")
        tip = datetime.strptime(r["gameday"]+" "+r["gametime"], "%Y-%m-%d %H:%M").replace(tzinfo=ET)
        h, a = r["home_score"], r["away_score"]
        require(bool(h) == bool(a), "NFL_PARTIAL")
        if h:
            require(int(r["result"]) == int(h)-int(a) and int(r["total"]) == int(h)+int(a)
                    and r["overtime"] in ("0", "1"), "NFL_SCORE")
        yield r["game_id"], tip, r["home_team"], r["away_team"], r["location"] == "Neutral", (
            "FINAL" if h else "UNSCORED"), h, a


def parse(league, day, raw, observed, unique):
    def decode(body):
        return json.loads(body, object_pairs_hook=unique)
    rows, seen, pairs = [], set(), set()
    reader = {"NBA":nba, "NFL":football, "CBB":college}[league]
    for key, tip, home, away, neutral, status, x, y in reader(raw, day, decode):
        fixture = (tip, frozenset((home, away)))
        require(tip.astimezone(ET).date() == day and key not in seen and fixture not in pairs, "DATE_OR_DUPLICATE")
        require(home != away and all(isinstance(t, str) and re.fullmatch("[a-zA-Z0-9-]+", t)
                                    and t not in ("None","0") for t in (home, away)), "TEAM")
        if league == "NBA":
            require(all(re.fullmatch("16106127[0-9]{2}", t) for t in (home, away)), "NBA_TEAM")
        seen.add(key)
        pairs.add(fixture)
        if status == "UNSCORED":
            require(tip > observed, "NFL_RESULT_PENDING")
            status = "SCHEDULED"
        require((status == "SCHEDULED") == (tip > observed), "EVENT_CLOCK")
        row = dict(id=key, start=tip.astimezone(timezone.utc).isoformat(), home=home, away=away,
                   neutral=neutral, status="STATUS_"+status)
        if status == "FINAL":
            require(all(re.fullmatch("[0-9]{1,3}", str(t)) for t in (x, y)) and
                    (league == "NFL" or int(x) != int(y)), "SCORE")
            row.update(home_points=int(x), away_points=int(y))
        rows.append(row)
    # These interfaces cannot prove an empty date solely from a blank response.
    require(rows, "EMPTY_REQUIRES_CONFIRMATION")
    return rows
