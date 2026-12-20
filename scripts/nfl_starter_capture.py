"""Club QB announcements and NFL game inactives mapped to weekly GSIS IDs.

Only a positive game-specific announcement names a starter. No exhaustive
active roster is claimed. Neither roster ACT nor omission proves a start.
"""
import csv
import datetime as dt
import hashlib
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from urllib.request import Request, urlopen

from scripts import daily_card_workflow as daily
from scripts.card_admission import CAPTURE_TTL, bound_file, require, require_fresh_nfl_edition
from scripts.nfl_official_status import ABBR, retain, words
from scripts.nfl_personnel_evidence import _article, inactive_players

# Concurrent club fetches can return identical index or error bytes.
# Serialize only publication so a second writer cannot observe an empty
# content-addressed file while the first is still flushing its response.
_PUBLISH = Lock()


def _publish(root, raw):
    with _PUBLISH:
        return retain(root, raw)


CLUB = dict(zip(
    "ARI ATL BAL BUF CAR CHI CIN CLE DAL DEN DET GB HOU IND JAX KC LA LAC LV MIA MIN NE NO NYG NYJ PHI PIT SEA SF TB TEN WAS".split(),
    ("azcardinals atlantafalcons baltimoreravens buffalobills panthers chicagobears bengals "
     "clevelandbrowns dallascowboys denverbroncos detroitlions packers houstontexans colts "
     "jaguars chiefs therams chargers raiders miamidolphins vikings patriots neworleanssaints "
     "giants newyorkjets philadelphiaeagles steelers seahawks 49ers buccaneers tennesseetitans commanders").split(),
    strict=True))


def _weekly(year):
    return ("https://github.com/nflverse/nflverse-data/releases/download/"
            f"weekly_rosters/roster_weekly_{int(year)}.csv")


def _origin(team):
    return "https://www." + CLUB[team] + ".com"


def _club_url(team, url):
    require(re.fullmatch(re.escape(_origin(team)) + r"/news/[A-Za-z0-9_-]+/?", url),
            "UNAPPROVED_TEAM_ARTICLE")
    return url


def _capture(root, url, scope, roster=False):
    started = daily.now()
    limit = 48_000_000 if roster else 4_000_000
    with urlopen(Request(url, headers={"User-Agent": "sports-model/research"}), timeout=8) as response:
        target = response.geturl()
        require(response.status == 200 and (target == url or
                (roster and target.startswith("https://release-assets.githubusercontent.com/"))),
                "STARTER_SOURCE_RESPONSE")
        raw = response.read(limit + 1)
    fetched = daily.now()
    require(0 < len(raw) <= limit, "STARTER_SOURCE_SIZE")
    source = _publish(root, raw)
    record = dict(url=url, scope=scope, status=200, start_utc=started.isoformat(),
                  fetched_utc=fetched.isoformat(), sha256=source["sha256"])
    receipt = _publish(root, json.dumps(record, sort_keys=True).encode())
    return dict(source=source, receipt=receipt)


def _club_capture(root, key, team, url):
    result = {}
    try:
        if not url:
            origin = _origin(team)
            result["index"] = _capture(root, origin + "/news/", [key, team, "index"])
            raw = bound_file(root, result["index"]["source"]).decode()
            links = re.findall(r'href="(?:' + re.escape(origin) + r')?(/news/[a-z0-9_-]*start[a-z0-9_-]*/?)"', raw, re.I)
            targets = {p for p in links if re.search(r"-(?:will-start|named-starter|to-start|starting-qb|starting-quarterback)(?:-|$)", p)}
            require(len(targets) == 1, "NO_UNIQUE_STARTER_ARTICLE")
            url = origin + targets.pop()
        result["url"] = _club_url(team, url)
        result["article"] = _capture(root, url, [key, team, "starter"])
    except Exception as exc:
        result["hold"] = str(exc)
    return result


def capture_starter_sources(report, output, urls=None):
    """Run once per status stage. Optional exact club article URLs by game and team."""
    result = dict(status="HOLD", games={}, action_authority=False)
    try:
        require(report.get("inactive_source", {}).get("status") == "CAPTURED_SOURCE_ONLY",
                "NO_INACTIVE_SOURCE")
        fixtures = [f for f in report["scheduled_fixtures"]
                    if f.get("away_team") in CLUB and f.get("home_team") in CLUB
                    and daily.now() < daily.instant(f["start_time_utc"])]
        require(fixtures, "NO_ELIGIBLE_FIXTURE")
        result["roster"] = _capture(output, _weekly(report["season"]),
                                    [report["date"], "identity"], roster=True)
        jobs = [(f["event_id"], f[side + "_team"]) for f in fixtures for side in ("away", "home")]
        with ThreadPoolExecutor(max_workers=6) as pool:
            pending = [(key, team, pool.submit(_club_capture, output, key, team,
                                               (urls or {}).get(key, {}).get(team)))
                       for key, team in jobs]
            for key, team, future in pending:
                result["games"].setdefault(key, {})[team] = future.result()
        result["status"] = "SOURCE_ATTEMPTED"
    except Exception as exc:
        result["reason"] = str(exc)
    return result


def _read(root, ref, url, scope, report, cutoff):
    raw = bound_file(root, ref["source"])
    r = json.loads(bound_file(root, ref["receipt"]))
    require(r["status"] == 200 and r["url"] == url and r["scope"] == scope
            and r["sha256"] == ref["source"]["sha256"], "STARTER_RECEIPT")
    fetched = daily.instant(r["fetched_utc"])
    require(daily.instant(report["started_at_utc"]) <= daily.instant(r["start_utc"])
            <= fetched <= daily.instant(report["finished_at_utc"]) <= cutoff
            and cutoff - fetched <= CAPTURE_TTL, "STARTER_CLOCK")
    return raw, fetched


def _headline(raw, url, fetched, cutoff, start):
    html = raw.decode()
    require(f'<link rel="canonical" href="{url}"' in html, "STARTER_CANONICAL")
    stamps = re.findall(r'<meta\s+property="article:published_time"\s+content="([^"]+)"', html, re.I)
    if not stamps:
        stamps = re.findall(r'<time\b[^>]*\bdatetime="([^"]+)"', html, re.I)
    require(len(set(stamps)) == 1 and daily.instant(stamps[0]) <= fetched, "STARTER_PUBLICATION")
    require_fresh_nfl_edition(stamps[0], cutoff.isoformat(), start.isoformat())
    headlines = re.findall(r"<h1\b[^>]*>(.*?)</h1>", html, re.I | re.S)
    require(len(headlines) == 1, "STARTER_HEADLINE")
    return words(headlines[0])


def _identity(name):
    return " ".join(name.casefold().replace(".", "").replace("’", "'").split())


def _team(team, opponent, week, title, rows, inactive):
    names = {}
    for row in rows:
        names.setdefault(_identity(row["full_name"]), []).append(row)
    starters = []
    for row in rows:
        if row["position"] != "QB":
            continue
        name = re.escape(row["full_name"])
        opp = re.escape(ABBR[opponent])
        match = re.fullmatch(
            rf"(?:QB |Quarterback )?{name} (?:will start|named starter|is the starter)"
            rf"(?: at quarterback| at QB)?(?: for (?:the )?{ABBR[team]})?"
            rf"(?: in Week {week})? (?:against|vs\.?|at) (?:the )?{opp}(?: in Week {week})?\.?",
            title, re.I)
        if match:
            starters.append(row)
    require(len(starters) == 1, "NO_EXPLICIT_STARTER")
    qb = starters[0]
    require(qb["status"] == "ACT" and len(names[_identity(qb["full_name"])]) == 1, "QB_ROSTER_CONFLICT")
    unavailable = {}
    for p in inactive:
        matches = names.get(_identity(p["name"]), [])
        require(len(matches) == 1, "INACTIVE_ID_UNRESOLVED")
        pid = matches[0]["gsis_id"]
        require(pid not in unavailable, "DUPLICATE_INACTIVE_ID")
        unavailable[pid] = matches[0]["full_name"]
    qid = qb["gsis_id"]
    require(qid not in unavailable, "CONFIRMED_QB_INACTIVE")
    require(all(re.fullmatch(r"00-\d{7}", p) for p in [qid, *unavailable]), "INVALID_GSIS")
    return dict(qb_id=qid, qb_name=qb["full_name"], qb_confirmed=True,
                active_ids=[qid], active_names={qid: qb["full_name"]}, active_roster_complete=False,
                inactive_ids=sorted(unavailable), inactive_names=unavailable)


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_starters(game, event, folder, report, cutoff):
    """Read from the separately verified same-run status stage and bound games.csv."""
    result = dict(status="HOLD", teams={}, reasons=[], action_authority=False,
                  event_id=game.get("game_id"), active_roster_complete=False)
    try:
        key, day = game["game_id"], game["gameday"]
        away, home = game["away_team"], game["home_team"]
        year, week = int(game["season"]), int(game["week"])
        start = dt.datetime.fromisoformat(day+"T"+game["gametime"]).replace(tzinfo=daily.EASTERN)
        asof = daily.instant(cutoff)
        require(asof < start and day == report["date"] and game["game_type"] == "REG"
                and (year, week) == (report["season"], report["week"])
                and key == f"{year}_{week:02d}_{away}_{home}" and away != home
                and set(event["teams"]) == {away, home}, "STARTER_EVENT")
        fixtures = [f for f in report["scheduled_fixtures"] if f["event_id"] == key]
        require(len(fixtures) == 1 and (fixtures[0]["away_team"], fixtures[0]["home_team"]) == (away, home)
                and daily.instant(fixtures[0]["start_time_utc"]) == start, "STARTER_SCHEDULE")
        source = report["starter_sources"]
        require(source["status"] == "SOURCE_ATTEMPTED", source.get("reason", "NO_STARTER_SOURCE"))
        raw, meta = _article(folder, report, "inactive", day, cutoff)
        require_fresh_nfl_edition(meta["issued"], cutoff, start.isoformat())
        blob, fetched = _read(folder, source["roster"], _weekly(year), [day, "identity"], report, asof)
        rows = [r for r in csv.DictReader(io.StringIO(blob.decode("utf-8-sig")))
                if r["team"] in {away, home} and r["season"] == str(year)
                and r["week"] == str(week) and r["game_type"] == "REG"]
        times = [fetched, daily.instant(meta["fetched"])]
        teams, used = {}, set()
        for team, opp in ((away, home), (home, away)):
            ref = source["games"][key][team]
            require("article" in ref, team + ":" + ref.get("hold", "MISSING_ARTICLE"))
            url = _club_url(team, ref["url"])
            article, when = _read(folder, ref["article"], url, [key, team, "starter"], report, asof)
            title = _headline(article, url, when, asof, start)
            inactive = inactive_players(raw, team)
            require(inactive == event["teams"][team]["inactive_players"], "INACTIVE_READBACK")
            item = _team(team, opp, week, title, [r for r in rows if r["team"] == team], inactive)
            ids = set(item["active_ids"] + item["inactive_ids"])
            require(not ids.intersection(used), "CROSS_TEAM_GSIS")
            used.update(ids)
            item["sources"] = dict(event_id=key, team=team, starter=ref["article"],
                                   roster=source["roster"], inactive=report["inactive_source"])
            item["source_sha256"] = _digest(item["sources"])
            teams[team] = item
            times.append(when)
        result.update(status="VERIFIED", teams=teams, retrieved_at_utc=max(times).isoformat(),
                      start_time_utc=start.astimezone(dt.timezone.utc).isoformat(),
                      source_sha256=_digest({k:v["source_sha256"] for k,v in teams.items()}))
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, OSError, csv.Error) as exc:
        result["reasons"].append(str(exc))
    return result
