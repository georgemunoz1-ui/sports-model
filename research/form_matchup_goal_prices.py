"""Reproduce the event-bound historical price extracts for the two goal sports.

NHL: Odds-API.io, © Outlier AS 2026, CC BY 4.0
(https://odds-api.io/datasets/odds-api-io-closing-odds-sample-2025-26.zip).
Filter to DraftKings, match exact oriented teams and start, then verify the
native final after the archive's shootout-score conversion. The operator's
full-game NHL rule includes overtime and a shootout goal for the winner
(https://sportsbook.draftkings.com/help/sport-rules/hockey). These are
arithmetic full-game comparisons, with no historical versioned house rules.

MLS: Football-Data.co.uk US MLS CSV (https://football-data.co.uk/new/USA.csv),
downloaded 2026-12-08. Filter Bet365's provider-reported closing decimal
B365CH/CD/CA triples to verified regulation fixtures. Interpret the printed
kickoff using Europe/London. A reviewed team-name crosswalk and matching
oriented scores are required in addition to the exact UTC kickoff. Neither
archive supplies individual quote observation timestamps.
"""
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import io
import math
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from pipelines.cards.nba_close_point_reference import ZIP_SHA
from research.form_matchup_goal_sports import schedule
from research.form_matchup_nba_prices import MEMBERS

MLS_SHA = "0248202015dec0e07d524cd6912e35b1176eadc9974ed5baf3f1af2e24d9b7d3"
MLS_NAMES = {
    "Atlanta Utd": "Atlanta United FC", "CF Montreal": "CF Montréal", "Charlotte": "Charlotte FC",
    "Chicago Fire": "Chicago Fire FC", "DC United": "D.C. United", "Houston Dynamo": "Houston Dynamo FC",
    "Inter Miami": "Inter Miami CF", "Los Angeles FC": "LAFC", "Los Angeles Galaxy": "LA Galaxy",
    "Minnesota United": "Minnesota United FC", "New York City": "New York City FC",
    "New York Red Bulls": "Red Bull New York", "Orlando City": "Orlando City SC",
    "Seattle Sounders": "Seattle Sounders FC", "St. Louis City": "St. Louis CITY SC",
}
COLUMNS = ["event_id", "home_ml_decimal", "away_ml_decimal", "draw_ml_decimal", "home_spread", "total_line",
           "home_spread_odds_decimal", "away_spread_odds_decimal", "over_odds_decimal", "under_odds_decimal"]


def _decimals(values):
    return all(v and math.isfinite(float(v)) and float(v) > 1 for v in values)


def _key(home, away, start):
    return home, away, start.astimezone(timezone.utc).isoformat()


def _native_games(history):
    by_key = {}
    for r in history:
        if r["season"] != 2026:
            continue
        k = _key(r["home_team"], r["away_team"], datetime.fromisoformat(r["start_time_utc"]))
        if k in by_key:
            raise ValueError("ambiguous native game")
        by_key[k] = r
    return by_key


def _so_final(event):
    h, a = int(event["home_score"]), int(event["away_score"])
    if event["shootout"] == "True":
        if h != a or event["result"] not in ("home", "away"):
            raise ValueError("inconsistent shootout result")
        return h + int(event["result"] == "home"), a + int(event["result"] == "away")
    if event["shootout"] != "False" or h == a or event["result"] != ("home" if h > a else "away"):
        raise ValueError("inconsistent NHL full-game result")
    return h, a


def hockey(events, quotes, history):
    native = _native_games(history)
    by_id = {r["event_id"]: r for r in events if r["league"] == "NHL"}
    if len(by_id) != sum(r["league"] == "NHL" for r in events):
        raise ValueError("duplicate provider event")
    pairs, seen = defaultdict(dict), set()
    for q in quotes:
        if q["league"] != "NHL" or q["bookmaker"] != "DraftKings" or q["market"] not in ("ML","Spread","Totals"):
            continue
        eid, product = q["event_id"], q["market"]
        e = by_id[eid]
        if product in pairs[eid] or any(e[k] != q[k] for k in (
            "league", "season", "kickoff_utc", "home_team", "away_team", "home_score", "away_score", "result"
        )):
            raise ValueError("NHL quote-to-event mismatch")
        pairs[eid][product] = q
    out, dispositions = [], Counter()
    for eid, e in by_id.items():
        k = _key(e["home_team"], e["away_team"], datetime.fromisoformat(e["kickoff_utc"].replace("Z", "+00:00")))
        game = native.get(k)
        if game is None or _so_final(e) != (game["home_score"], game["away_score"]):
            dispositions["out_of_scope_or_identity_mismatch"] += 1
            continue
        if game["event_id"] in seen:
            raise ValueError("duplicate crosswalk match")
        seen.add(game["event_id"])
        row = {"event_id": game["event_id"]}
        for product, q in pairs[eid].items():
            if product == "Totals":
                odds = q["price_over"], q["price_under"]
                if not _decimals(odds) or not math.isfinite(float(q["line"])) or float(q["line"]) <= 0:
                    raise ValueError("invalid NHL total contract")
                row.update(total_line=q["line"], over_odds_decimal=odds[0], under_odds_decimal=odds[1])
            else:
                odds = q["price_home"], q["price_away"]
                if not _decimals(odds) or q["price_draw"]:
                    raise ValueError("invalid NHL two-way price")
                if product == "ML" and not q["line"]:
                    row.update(home_ml_decimal=odds[0], away_ml_decimal=odds[1])
                elif product == "Spread" and abs(float(q["line"])) == 1.5:
                    row.update(home_spread=q["line"], home_spread_odds_decimal=odds[0], away_spread_odds_decimal=odds[1])
                else:
                    raise ValueError("invalid NHL product line")
        if len(row) > 1:
            out.append(row)
            dispositions["matched_with_prices"] += 1
        else:
            dispositions["matched_without_prices"] += 1
    return out, dispositions


def soccer(records, history):
    native = _native_games(history)
    out, seen, dispositions = [], set(), Counter()
    for r in records:
        if r["Country"] != "USA" or r["League"] != "MLS" or r["Season"] != "2026":
            continue
        local = datetime.strptime(r["Date"] + " " + r["Time"], "%d/%m/%Y %H:%M").replace(tzinfo=ZoneInfo("Europe/London"))
        k = _key(MLS_NAMES.get(r["Home"], r["Home"]), MLS_NAMES.get(r["Away"],r["Away"]), local)
        game = native.get(k)
        h, a = int(r["HG"]), int(r["AG"])
        if not game or (h, a) != (game["home_score"], game["away_score"]):
            dispositions["out_of_scope_or_identity_mismatch"] += 1
            continue
        if k in seen or r["Res"] != ("H" if h>a else "A" if a>h else "D"):
            raise ValueError("duplicate or contradictory MLS event")
        seen.add(k)
        odds = [r[k] for k in ("B365CH", "B365CD", "B365CA")]
        if not _decimals(odds):
            dispositions["incomplete_bet365_triple"] += 1
            continue
        out.append(dict(event_id=game["event_id"], home_ml_decimal=odds[0], draw_ml_decimal=odds[1],
                        away_ml_decimal=odds[2]))
        dispositions["matched_with_prices"] += 1
    return out, dispositions


def rebuild_quotes(league, raw_source, normalized_history, output):
    raw = Path(raw_source).read_bytes()
    if sha256(raw).hexdigest() != (ZIP_SHA if league == "nhl" else MLS_SHA):
        raise ValueError("unreviewed raw market archive")
    games = schedule(Path(normalized_history).read_bytes())
    if league == "nhl":
        with ZipFile(io.BytesIO(raw)) as z:
            tables = []
            for member in ("events.csv","closing_odds.csv"):
                contents = z.read(member)
                if sha256(contents).hexdigest()!=MEMBERS[member]:
                    raise ValueError("market member checksum mismatch")
                tables.append(list(csv.DictReader(io.StringIO(contents.decode()))))
        rows, dispositions = hockey(*tables, games)
    else:
        rows, dispositions = soccer(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))), games)
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(rows,key=lambda r:r["event_id"]))
    Path(output).write_bytes(gzip.compress(stream.getvalue().encode(), mtime=0))
    return dispositions
