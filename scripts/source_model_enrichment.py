"""Read-only, pre-inference checks against independent official schedule captures.

No market data, scores, provider IDs or reports enter a model package. Recompute
the native rest and neutral-site fields from the checked official event where
available. A positive contradiction holds the league because the registered
runner reads a whole package. No source silence can certify completeness.
"""
from __future__ import annotations

import datetime as dt
from hashlib import sha256
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from scripts import capture_source_schedules as schedules

PACIFIC = ZoneInfo("America/Los_Angeles")
SIDES = ("away", "home")

# Exact full names in the native operational package. Official team IDs and
# native provider IDs use different namespaces. Never compare IDs across them.
NBA = dict(zip(
    "ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS".split(),
    ("Atlanta Hawks|Boston Celtics|Brooklyn Nets|Charlotte Hornets|Chicago Bulls|Cleveland Cavaliers|"
     "Dallas Mavericks|Denver Nuggets|Detroit Pistons|Golden State Warriors|Houston Rockets|Indiana Pacers|"
     "LA Clippers|Los Angeles Lakers|Memphis Grizzlies|Miami Heat|Milwaukee Bucks|Minnesota Timberwolves|"
     "New Orleans Pelicans|New York Knicks|Oklahoma City Thunder|Orlando Magic|Philadelphia 76ers|Phoenix Suns|"
     "Portland Trail Blazers|Sacramento Kings|San Antonio Spurs|Toronto Raptors|Utah Jazz|Washington Wizards").split("|"),
    strict=True))
NHL = dict(zip(
    "ANA BOS BUF CAR CBJ CGY CHI COL DAL DET EDM FLA LAK MIN MTL NJD NSH NYI NYR OTT PHI PIT SEA SJS STL TBL TOR UTA VAN VGK WPG WSH".split(),
    ("Anaheim Ducks|Boston Bruins|Buffalo Sabres|Carolina Hurricanes|Columbus Blue Jackets|Calgary Flames|"
     "Chicago Blackhawks|Colorado Avalanche|Dallas Stars|Detroit Red Wings|Edmonton Oilers|Florida Panthers|"
     "Los Angeles Kings|Minnesota Wild|Montreal Canadiens|New Jersey Devils|Nashville Predators|New York Islanders|"
     "New York Rangers|Ottawa Senators|Philadelphia Flyers|Pittsburgh Penguins|Seattle Kraken|San Jose Sharks|"
     "St. Louis Blues|Tampa Bay Lightning|Toronto Maple Leafs|Utah Mammoth|Vancouver Canucks|Vegas Golden Knights|"
     "Winnipeg Jets|Washington Capitals").split("|"), strict=True))
ALIASES = {"Los Angeles Clippers": "LA Clippers", "Montréal Canadiens": "Montreal Canadiens"}


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _hash(data):
    return sha256(data).hexdigest()


def _read(path):
    raw = path.read_bytes()
    return json.loads(raw), _hash(raw)


def _details(raw, league):
    """Allowlist official fields. In particular never consume game scores or odds."""
    if league == "nba":
        tag, = re.findall(rb'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
        props = json.loads(tag)["props"]["pageProps"]
        for module in props["gameCardFeed"]["modules"]:
            for card in module.get("cards", []):
                g = card.get("cardData", {})
                if g.get("gameId"):
                    yield str(g["gameId"]), dict(
                        teams=[NBA[g[s+"Team"]["teamTricode"]] for s in SIDES],
                        neutral=g.get("isNeutral"), scheduled=type(g["gameStatus"]) is int and g["gameStatus"] == 1,
                        status=g["gameStatus"])
    elif league == "nhl":
        for g in json.loads(raw)["games"]:
            yield str(g["id"]), dict(
                teams=[NHL[g[s+"Team"]["abbrev"]] for s in SIDES],
                neutral=g.get("neutralSite"), status=g["gameState"],
                scheduled=g["gameState"] in {"FUT", "PRE"} and g["gameScheduleState"] == "OK")
    elif league == "mlb":
        from harness.mlb_form_state import normalize_team
        for block in json.loads(raw)["dates"]:
            for g in block["games"]:
                state = g["status"]
                teams = [g["teams"][s] for s in SIDES]
                yield str(g["gamePk"]), dict(
                    teams=[normalize_team(t["team"]["name"]) for t in teams],
                    pitcher_ids=[t.get("probablePitcher", {}).get("id") for t in teams],
                    scheduled=state["abstractGameState"] == "Preview"
                    and state["detailedState"] not in {"Postponed", "Cancelled", "Suspended"},
                    status=state["detailedState"])
    elif league == "wnba":
        from harness.wnba_model_v1 import _xw
        data = json.loads(raw)["leagueSchedule"]
        for block in data["gameDates"]:
            for g in block["games"]:
                yield str(g["gameId"]), dict(
                    teams=[_xw(g[s+"Team"]["teamTricode"], int(data["seasonYear"])) for s in SIDES],
                    scheduled=type(g["gameStatus"]) is int and g["gameStatus"] == 1,
                    status=g["gameStatus"])


# Club codes corroborated by the official Sprint match slugs. These IDs belong
# to MLS only. No alias, shared city, or kickoff alone can identify a matchup.
MLS = {"MLS-CLU-"+code.zfill(6): name for code,name in {
    "P":"Portland Timbers","J":"Colorado Rapids","1L":"St. Louis CITY SC","Q":"San Jose Earthquakes",
    "K":"Sporting Kansas City","5":"FC Dallas","H":"Houston Dynamo FC","65":"San Diego FC",
    "F":"Chicago Fire FC","4":"New York City FC","2":"Philadelphia Union","B":"New York Red Bulls",
    "E":"Columbus Crew","8":"Inter Miami CF","7":"FC Cincinnati","M":"Toronto FC",
    "N":"New England Revolution","A":"Atlanta United FC","6":"CF Montréal","9":"Nashville SC",
    "I":"Charlotte FC","D":"D.C. United","1":"LAFC","C":"Vancouver Whitecaps","R":"Real Salt Lake",
    "L":"Minnesota United FC","S":"Seattle Sounders FC","3":"Austin FC","O":"Orlando City SC","G":"LA Galaxy"
}.items()}


def _sprint(root, day, at, ttl, audit):
    from scripts import source_mls
    path = root/"mls-schedule/report.json"
    receipt, report_hash = _read(path)
    if receipt["status"] in ("FAILED","OUT_OF_SCOPE"):
        raise FileNotFoundError("MLS_SPRINT_UNAVAILABLE")
    manifest = json.loads((root/"scan.json").read_bytes())
    _check(manifest["mls_sprint_sha256"] == report_hash and manifest["date_et"]==day
           and manifest["action_authority"] is False, "MLS_SCAN_BINDING")
    verified = source_mls.verify(day,root)
    times = [schedules.clock(p["retrieved_utc"]) for p in verified["pages"]]
    _check(times and max(times)<=at, "MLS_CLOCK")
    if at-min(times)>dt.timedelta(hours=ttl):
        raise FileNotFoundError("STALE_SCHEDULE")
    audit.update(scan_sha256=_hash((root/"scan.json").read_bytes()), report_sha256=report_hash,
                 source_sha256=_digest([p["sha256"] for p in verified["pages"]]),
                 retrieved_utc=max(times).isoformat(), source_status=verified["status"],
                 unconfirmed=len(verified["held"]), source="MLS_SPRINT_OFFICIAL")
    return [dict(row, teams=[MLS[row[s]] for s in SIDES],scheduled=True) for row in verified["events"]]


def _official(root, day, league, at, ttl, audit):
    manifest, audit["scan_sha256"] = _read(root/"scan.json")
    directory = root/"schedule"
    report, audit["report_sha256"] = _read(directory/"report.json")
    stage = manifest["stages"]["schedule"]
    _check(manifest["date_et"] == day and manifest["action_authority"] is False
           and manifest["forecast_input"] is False and report["forecast_input"] is False
           and report["schema"] == "research.source_schedules.v1"
           and stage["report_sha256"] == audit["report_sha256"], "SCAN_BINDING")
    _check(stage["parser_matches"] is True and report["parser_sha256"] == _hash(Path(schedules.__file__).read_bytes()),
           "SCHEDULE_PARSER_DRIFT")
    row, = [s for s in report["sources"] if s["league"] == league.upper()]
    date = dt.date.fromisoformat(day)
    url = schedules.routes(date)[league.upper()]
    _check(row["date_et"] == day and row["url"] == url, "SCHEDULE_SCOPE")
    audit.update(url=url, source_status=row["status"])
    if row["status"] == "FAILED":
        raise FileNotFoundError("SCHEDULE_CAPTURE_FAILED")
    _check(row["historical_only"] is False and row["file"] == league.upper()+".raw"
           and row["http"] == 200 and row["final_url"] == url, "ROUTE")
    path = directory/row["file"]
    _check(path.resolve().parent == directory.resolve(), "SCHEDULE_PATH")
    raw = path.read_bytes()
    audit.update(source_sha256=_hash(raw), retrieved_utc=row["retrieved_utc"])
    _check(audit["source_sha256"] == row["sha256"], "SCHEDULE_HASH")
    age = at-schedules.clock(row["retrieved_utc"])
    _check(age >= dt.timedelta(0), "FUTURE_SCHEDULE")
    if age > dt.timedelta(hours=ttl):
        raise FileNotFoundError("STALE_SCHEDULE")
    if league == "wnba" and "season_parser_sha256" in row:
        _check(row["season_parser_sha256"] == _hash(Path(schedules.wnba.__file__).read_bytes()), "SEASON_PARSER")
        list(schedules.wnba.schedule_events(raw, date))
    rows = schedules.parse(raw, league.upper(), date)
    _check(rows == row["events"] and row["status"] == ("PARSED" if rows else "NO_MATCHED_FIXTURES"),
           "SCHEDULE_REPLAY")
    pairs = list(_details(raw, league)) if rows else []
    details = dict(pairs)
    _check(len(details) == len(pairs), "AMBIGUOUS_PROVIDER_ID")
    return [r | details[r["provider_id"]] for r in rows]


def _compare(event, official, package, at):
    league = package["league"]
    start = schedules.clock(event["start_time_utc"])
    teams = [ALIASES.get(event[s+"_team"], event[s+"_team"]) for s in SIDES]
    row = dict(event_id=event["event_id"], start_time_utc=event["start_time_utc"], teams=teams)
    if start <= at:
        return dict(row, status="POST_START")
    if league!="mls" and start.astimezone(schedules.ET).date() != start.astimezone(PACIFIC).date():
        return dict(row, status="OUTSIDE_ET_SCAN")
    if league in ("nba", "nhl", "mls"):
        candidates = [g for g in official if set(g["teams"]) == set(teams)]
    else:
        candidates = [g for g in official if event["event_id"] == league.upper()+":"+g["provider_id"]]
    if not candidates:
        return dict(row, status="UNMATCHED")
    if len(candidates) != 1:
        return dict(row, status="CONFLICT", reasons=["AMBIGUOUS_OFFICIAL_EVENT"])
    game, = candidates
    row["official"] = game
    problems = []
    if teams != game["teams"]:
        problems.append("TEAMS_OR_ORIENTATION")
    if schedules.clock(game["start_utc"]) != start:
        problems.append("START")
    if not game["scheduled"]:
        problems.append("NOT_SCHEDULED")
    if league in ("nba", "nhl"):
        if type(game["neutral"]) is not bool:
            return dict(row, status="CONFLICT" if problems else "VENUE_UNKNOWN", reasons=problems)
        if game["neutral"] is not event["neutral_site"]:
            problems.append("NEUTRAL_SITE")
        if not problems:
            from models.current.baseline import feature
            replay = dict(event, start_time_utc=game["start_utc"], neutral_site=game["neutral"])
            x = feature(package["team_state"], replay, package["prior"])
            row["checked_features"] = {k: x[k] for k in ("home_rest", "away_rest", "neutral")}
    if league == "mls" and not problems:
        from models.current.baseline import feature
        x = feature(package["team_state"],dict(event,start_time_utc=game["start_utc"]),package["prior"])
        row["checked_features"] = {k:x[k] for k in ("home_rest","away_rest")}
    if league == "mlb":
        for side, pid in zip(SIDES, game["pitcher_ids"]):
            native = str(event[side+"_pitcher_id"])
            expected = str(pid) if pid is not None else f"unknown:{game['provider_id']}:{side}"
            if native != expected:
                problems.append(side.upper()+"_PROBABLE_STARTER")
    if not problems:
        row.update(event_sha256=_digest(event), expected_fields=_facts(event, game, league))
        if league == "mlb":
            row["starter_states_sha256"] = _digest({
                "sp_"+s: package["starter_state"][str(event[s+"_pitcher_id"])] for s in SIDES})
    return dict(row, status="CONFLICT" if problems else "MATCHED", reasons=problems)


def enrich(package_root: Path, scan_root: Path, league: str, day: str) -> dict:
    """Return a preflight receipt. Caller retains it and enforces block_inference."""
    at = _now()
    audit = dict(schema="research.official_schedule_preflight.v1", league=league, date=day,
                 checked_utc=at.isoformat(), checker_sha256=_hash(Path(__file__).read_bytes()),
                 source_sha256=None, checked_count=0, matched_count=0, events=[],
                 block_inference=False, model_features_changed=False,
                 source_as_predictor=False, action_authority=False)
    if league == "mls" and not (scan_root/"mls-schedule/report.json").is_file():
        return dict(audit, status="HISTORICAL_ONLY")
    if league not in {"nba", "nhl", "mlb", "wnba", "mls"}:
        return dict(audit, status="NOT_SUPPORTED")
    package, audit["package_sha256"] = _read(package_root/league/"package.json")
    _check(package["league"] == league and package["action_authority"] is False
           and day in package["covered_dates"], "NATIVE_PACKAGE_SCOPE")
    events = [e for e in package["events"] if e["slate_date"] == day]
    audit.update(model_id=package["model_id"], model_sha256=package["model_sha256"], target_count=len(events))
    if not events:
        return dict(audit, status="NO_NATIVE_TARGETS")
    try:
        official = (_sprint(scan_root,day,at,package["ttl_hours"],audit) if league=="mls" else
                    _official(scan_root, day, league, at, package["ttl_hours"], audit))
        _check(len({e["event_id"] for e in events}) == len(events), "DUPLICATE_NATIVE_EVENT")
        for event in events:
            _check(schedules.clock(event["start_time_utc"]).astimezone(PACIFIC).date().isoformat() == day,
                   "NATIVE_SLATE_DATE")
            audit["events"].append(_compare(event, official, package, at))
        ids = [r["official"]["provider_id"] for r in audit["events"] if r.get("official")]
        _check(len(set(ids)) == len(ids), "DUPLICATE_OFFICIAL_JOIN")
    except FileNotFoundError as exc:
        return dict(audit, status="SOURCE_UNAVAILABLE", reason=str(exc))
    except (KeyError, ValueError, AttributeError, TypeError, OSError, OverflowError) as exc:
        return dict(audit, status="SOURCE_CHECK_FAILED", reason=str(exc), block_inference=True)
    states = [e["status"] for e in audit["events"]]
    matched = states.count("MATCHED")
    conflict = "CONFLICT" in states
    status = "SOURCE_SCHEDULE_CONFLICT" if conflict else "MATCHED" if matched == len(events) else "PARTIAL"
    return dict(audit, status=status, block_inference=conflict, matched_count=matched,
                checked_count=len(ids), official_sample_count=len(official))


def _digest(value):
    return _hash(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def _facts(event, official, league):
    """Materialize only native fields from source. Representation must stay identical."""
    start = schedules.clock(official["start_utc"])
    stamp = event["start_time_utc"]
    if stamp.endswith("Z"):
        value = start.isoformat().replace("+00:00", "Z")
    else:
        value = start.isoformat()
    facts = {"start_time_utc": value}
    if league in {"nba", "nhl"}:
        facts["neutral_site"] = official["neutral"]
    else:
        for i, side in enumerate(SIDES):
            facts[side+"_team"] = official["teams"][i]
            if league == "mlb" and official["pitcher_ids"][i] is not None:
                native = event[side+"_pitcher_id"]
                pid = official["pitcher_ids"][i]
                _check(type(native) in (int, str) and str(native) == str(pid), "STARTER_ID_TYPE")
                facts[side+"_pitcher_id"] = type(native)(pid)
    if value != stamp and schedules.clock(stamp) == start:
        # A different offset or optional fractional seconds must not change the native encoding.
        facts.pop("start_time_utc")
    return facts


def bind_schedule(package_root, scan_root, league, day, cutoff, schedule, context):
    """Called after native package validation, before any model or availability inference."""
    report = enrich(package_root, scan_root, league, day)
    _check(not report["block_inference"] and report["status"] in {"MATCHED", "PARTIAL"}
           and report["package_sha256"] == context["package_sha256"], "OFFICIAL_PREFLIGHT_REQUIRED")
    _check(schedules.clock(report["retrieved_utc"]) <= schedules.clock(cutoff) <= _now(),
           "OFFICIAL_SCHEDULE_AFTER_CUTOFF")
    package = context["package"]
    _check([e for e in package["events"] if e["slate_date"] == day] == schedule,
           "SCHEDULE_PACKAGE_DRIFT")
    matches = {x["event_id"]: x for x in report["events"] if x["status"] == "MATCHED"}
    revised, bindings = {}, {}
    for event in schedule:
        eid = event["event_id"]
        if eid not in matches:
            continue
        game = matches[eid]["official"]
        facts = _facts(event, game, league)
        derived = event | facts
        _check(_digest(derived) == _digest(event), "OFFICIAL_WOULD_CHANGE_NATIVE_INPUT")
        revised[eid] = derived
        bindings[eid] = dict(provider_id=game["provider_id"], fields=facts,
                             event_sha256=_digest(derived))
    # Availability stages re-read parent events from the in-memory package.
    package_copy = dict(package, events=[revised.get(e["event_id"], e) for e in package["events"]])
    _check(_digest(package_copy) == _digest(package), "OFFICIAL_PACKAGE_CONTENT_CHANGED")
    trace = {key: report[key] for key in ("scan_sha256", "source_sha256", "package_sha256",
                                          "report_sha256", "checker_sha256", "retrieved_utc")}
    trace.update(bindings=bindings, model_features_changed=False, action_authority=False)
    return ([revised.get(e["event_id"], e) for e in schedule], dict(context, package=package_copy), trace)


def verify_inference(report: dict, card: dict) -> dict:
    """Compare actual generated rows to the preflight. No forecast upgrades or new grades."""
    evidence = dict(schema="research.official_schedule_inference.v1", events=[], verified_count=0,
                    independent_predictor=False, action_authority=False)
    if not report.get("matched_count") or report.get("block_inference"):
        return dict(evidence, status="NO_MATCHED_INFERENCE")
    trace = card.get("official_schedule_trace")
    if not trace:
        return dict(evidence, status="NO_RUNNER_TRACE")
    league = report["league"]
    _check(card["league"].lower() == league and card["card_date"] == report["date"]
           and all(report[k] == trace[k] for k in ("source_sha256", "package_sha256", "scan_sha256",
                                                   "report_sha256", "checker_sha256", "retrieved_utc")),
           "OFFICIAL_TRACE_BINDING")
    expected = {x["event_id"]: x for x in report["events"] if x["status"] == "MATCHED"}
    seen = set()
    for row in card["forecasts"]:
        eid = row["event_id"]
        if row.get("forecast_status") != "FORECAST_GENERATED" or eid not in expected:
            continue
        _check(eid not in seen, "OFFICIAL_DUPLICATE_FORECAST")
        seen.add(eid)
        entry = expected[eid]
        binding = trace["bindings"][eid]
        _check(binding["provider_id"] == entry["official"]["provider_id"]
               and binding["event_sha256"] == entry["event_sha256"]
               and binding["fields"] == entry["expected_fields"]
               and row["start_time_utc"] == entry["start_time_utc"]
               and [ALIASES.get(row[s+"_team"], row[s+"_team"]) for s in SIDES] == entry["teams"]
               and schedules.clock(trace["retrieved_utc"]) <= schedules.clock(card["as_of_utc"])
               < schedules.clock(entry["start_time_utc"]), "OFFICIAL_EVENT_BINDING")
        snapshot = row["model_input_snapshot"]
        _check(_digest(snapshot) == row["input_snapshot_hash"], "OFFICIAL_SNAPSHOT_DIGEST")
        features = entry.get("checked_features", {})
        if row["model_id"] == report["model_id"]:
            _check(row["model_state_config_hash"] == report["model_sha256"]
                   and all(snapshot.get(k) == v for k, v in features.items()), "OFFICIAL_FEATURE_DRIFT")
            if league == "mlb":
                _check(_digest({k: snapshot[k] for k in ("sp_home", "sp_away")})
                       == entry["starter_states_sha256"], "OFFICIAL_PITCHER_DRIFT")
        else:
            # Availability children consume a parent margin, not individual rest features.
            from models.current.availability import IDS
            _check(league in IDS and row["model_id"] == IDS[league], "OFFICIAL_UNRECOGNIZED_CHILD")
            features = {}
        evidence["events"].append(dict(event_id=eid, input_snapshot_hash=row["input_snapshot_hash"],
                                       model_id=row["model_id"], bound_fields=binding["fields"],
                                       matched_features=features))
    n = len(evidence["events"])
    return dict(evidence, verified_count=n, source_sha256=trace["source_sha256"],
                status="BOUND" if n == len(expected) else "PARTIAL")
