"""Independent date-scoped schedule checks. Never assert completeness from provider silence.

This research path exports identifiers, participants and clocks only. MLB, NBA,
WNBA and NHL use league sources. The other providers are secondary. ASA is
historical only. A source-specific ID is never a canonical registration ID.
"""
import argparse
import csv
import datetime as dt
import hashlib
import http.client
import io
import json
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import source_wnba_recovery as wnba
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc


def routes(day):
    season = day.year - int(day.month <= 2)
    return {
        "NBA": f"https://www.nba.com/games?date={day}",
        "NHL": f"https://api-web.nhle.com/v1/score/{day}",
        "MLB": f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={day}&hydrate=probablePitcher,linescore",
        "WNBA": wnba.schedule_url(day.year),
        "CBB": f"https://ncaa-api.henrygd.me/scoreboard/basketball-men/d1/{day:%Y/%m/%d}/all-conf",
        "CFB": "https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/main/"
               f"schedules/parquet/cfb_schedules_{season}.parquet",
        "NFL": "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv",
        "MLS": f"https://app.americansocceranalysis.com/api/v1/mls/games?season_name={day.year}",
    }


def clock(value):
    t = dt.datetime.fromisoformat(value.replace(" UTC", "+00:00").replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("NAIVE_START")
    return t


def events(raw, league, day):
    if league == "NBA":
        tag, = re.findall(rb'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
        data = json.loads(tag)["props"]["pageProps"]
        if data["selectedDate"] != str(day):
            raise ValueError("NBA_WRONG_DATE")
        for module in data["gameCardFeed"]["modules"]:
            for card in module.get("cards", []):
                g = card.get("cardData", {})
                if g.get("gameId"):
                    yield g["gameId"], g["awayTeam"]["teamId"], g["homeTeam"]["teamId"], clock(g["gameTimeUtc"])
    elif league == "NHL":
        data = json.loads(raw)
        if data["currentDate"] != str(day):
            raise ValueError("NHL_WRONG_DATE")
        for g in data["games"]:
            yield g["id"], g["awayTeam"]["id"], g["homeTeam"]["id"], clock(g["startTimeUTC"])
    elif league == "WNBA":
        data = json.loads(raw)["leagueSchedule"]
        if int(data["seasonYear"]) != day.year:
            raise ValueError("WNBA_SEASON_MISMATCH_"+str(data["seasonYear"]))
        for block in data["gameDates"]:
            for g in block["games"]:
                yield g["gameId"], g["awayTeam"]["teamId"], g["homeTeam"]["teamId"], clock(g["gameDateTimeUTC"])
    elif league == "MLB":
        for block in json.loads(raw)["dates"]:
            for g in block["games"]:
                t = g["teams"]
                yield g["gamePk"], t["away"]["team"]["id"], t["home"]["team"]["id"], clock(g["gameDate"])
    elif league == "MLS":
        for g in json.loads(raw):
            if int(g["season_name"]) != day.year:
                raise ValueError("MLS_SEASON_MISMATCH")
            yield g["game_id"], g["away_team_id"], g["home_team_id"], clock(g["date_time_utc"])
    elif league == "CBB":
        for item in json.loads(raw)["games"]:
            g = item["game"]
            if g["startDate"] != day.strftime("%m/%d/%Y"):
                raise ValueError("CBB_WRONG_DATE")
            yield (g["gameID"], g["away"]["names"]["seo"], g["home"]["names"]["seo"],
                   dt.datetime.fromtimestamp(int(g["startTimeEpoch"]), UTC))
    elif league == "NFL":
        for g in csv.DictReader(io.StringIO(raw.decode())):
            if g["gameday"] == str(day):
                start = dt.datetime.fromisoformat(g["gameday"]+"T"+g["gametime"]).replace(tzinfo=ET)
                yield g["game_id"], g["away_team"], g["home_team"], start
    elif league == "CFB":
        import pyarrow.parquet as pq
        cols = ["game_id", "away_id", "home_id", "start_date", "away_division", "home_division",
                "start_time_tbd", "season"]
        for g in pq.read_table(io.BytesIO(raw), columns=cols).to_pylist():
            if int(g["season"]) != day.year-int(day.month <= 2):
                raise ValueError("CFB_SEASON_MISMATCH")
            if g["away_division"] == g["home_division"] == "fbs":
                start = clock(g["start_date"])
                if start.astimezone(ET).date() == day and g["start_time_tbd"] is not False:
                    raise ValueError("TIME_UNCONFIRMED")
                yield g["game_id"], g["away_id"], g["home_id"], start
    else:
        raise ValueError("UNKNOWN_LEAGUE")


def parse(raw, league, day):
    seen = set()
    rows = []
    for event, away, home, t in events(raw, league, day):
        if t.astimezone(ET).date() != day:
            continue
        if (not all(type(x) in (int, str) and x and str(x).strip() for x in (event, away, home))
                or str(away) == str(home) or str(event) in seen):
            raise ValueError("EVENT_IDENTITY")
        seen.add(str(event))
        rows.append(dict(provider_id=str(event), away=str(away), home=str(home),
                         start_utc=t.astimezone(UTC).isoformat()))
    return rows


def capture(path, day, league, url):
    row = dict(league=league, url=url, date_et=str(day), status="FAILED",
               historical_only=league == "MLS", schedule_complete=None)
    try:
        with urlopen(Request(url, headers={"User-Agent": "sports-model-research/1"}), timeout=18) as r:
            row.update(http=r.status, final_url=r.url)
            if r.url != url:
                raise ValueError("REDIRECT_REVIEW")
            b = r.read(25000001)
        if len(b) > 25000000:
            raise ValueError("RESPONSE_LIMIT")
        row.update(retrieved_utc=dt.datetime.now(UTC).isoformat(), sha256=hashlib.sha256(b).hexdigest(), file=league+".raw")
        with (path/row["file"]).open("xb") as f:
            f.write(b)
        if league == "WNBA":
            if url != wnba.schedule_url(day.year):
                raise ValueError("WNBA_SEASON_ROUTE")
            row["season_parser_sha256"] = hashlib.sha256(Path(wnba.__file__).read_bytes()).hexdigest()
            list(wnba.schedule_events(b, day))
        data = parse(b, league, day)
        row.update(events=data, status="PARSED" if data else "NO_MATCHED_FIXTURES")
    except (OSError, ImportError, http.client.HTTPException, ValueError, AttributeError, TypeError, KeyError, OverflowError) as e:
        row.update(error=str(e)[:160], finished=dt.datetime.now(UTC).isoformat())
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--date", type=dt.date.fromisoformat, required=True, help="Eastern sample date")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    results = [capture(args.output, args.date, k, url) for k, url in routes(args.date).items()]
    with (args.output/"report.json").open("x") as f:
        json.dump(dict(schema="research.source_schedules.v1", sources=results, forecast_input=False,
                       parser_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()), f, sort_keys=True)
    for r in results:
        print(r["league"], r["status"], len(r.get("events", [])), r.get("error", ""))
    return 2 if any(r["status"] != "PARSED" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
