"""Source-only, same-run personnel audit. Never change the selected QB arm.

An inactive list can refute a schedule assignment. Absence from that list,
an empty injury report or a healthy designation cannot confirm a starter.
"""
import csv
import datetime as dt
import json
import os
import re
from urllib.request import Request, urlopen

from scripts import daily_card_workflow as daily
from scripts.card_admission import CAPTURE_TTL, bound_file, require, require_fresh_nfl_edition
from scripts.nfl_official_status import ABBR, POSITION, decode, issued_at, retain, words

ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError)


def inactive_url(season, week):
    return f"https://www.nfl.com/news/nfl-week-{int(week)}-inactives-players-ruled-out-sunday-{int(season)}-season"


def capture_inactives(day, season, week, output):
    """Attempt a single season-specific Sunday edition before native issuance."""
    if dt.date.fromisoformat(day).weekday() != 6:
        return {"status": "HOLD", "reason": "NO_SUPPORTED_INACTIVE_EDITION"}
    url = inactive_url(season, week)
    start = daily.now().isoformat()
    try:
        with urlopen(Request(url, headers={"User-Agent": "sports-model/research"}), timeout=15) as r:
            require(r.status == 200 and r.geturl() == url, "INACTIVE_SOURCE_RESPONSE")
            raw = r.read(8_000_001)
        fetched = daily.now().isoformat()
        require(0 < len(raw) <= 8_000_000, "INACTIVE_SOURCE_SIZE")
        source = retain(output, raw)
        receipt = retain(output, json.dumps(dict(url=url, status=200, start_utc=start,
                                                 fetched_utc=fetched, sha256=source["sha256"]),
                                            sort_keys=True).encode())
        return dict(status="CAPTURED_SOURCE_ONLY", source=source, receipt=receipt)
    except Exception as exc:
        # A failed optional source must not erase the independently acquired weekly artifact.
        return dict(status="HOLD", reason=f"{type(exc).__name__}:{exc}", url=url, start_utc=start)


def inactive_players(raw, team):
    body = raw.decode().split("<script>self.__next_f")[0]
    sections = [text for label, text in re.findall(r"<h3\b[^>]*>(.*?)</h3>\s*<ul\b[^>]*>(.*?)</ul>", body, re.S)
                if words(label) == ABBR[team]]
    require(len(sections) == 1, "INACTIVE_TEAM_SECTION")
    players = []
    for li in re.findall(r"<li\b[^>]*>(.*?)</li>", sections[0], re.S):
        match = re.fullmatch(rf"({POSITION})\s+([^():,]+?)(?:\s+\(([^()]*)\))?", words(li))
        require(match, "UNPARSED_INACTIVE_PLAYER")
        position, name, note = match.groups()
        require(name.strip() and name not in {p["name"] for p in players}, "DUPLICATE_INACTIVE")
        players.append(dict(position=position.upper(), name=name.strip(), note=note))
    require(players, "INACTIVE_TEAM_EMPTY")
    return players


def _article(root, report, kind, day, cutoff):
    season, week = report["season"], report["week"]
    if kind == "weekly":
        require(report["status"] == "CAPTURED_SOURCE_ONLY", "WEEKLY_SOURCE_HELD")
        descriptor = json.loads(bound_file(root, {"path": "weekly/manifest.json",
                                                  "sha256": report["descriptor_sha256"]}))
        root = root / "weekly"
        url = f"https://www.nfl.com/news/nfl-week-{week}-injury-report-{season}-season"
        require(descriptor["source"]["sha256"] == report["source_sha256"]
                and descriptor["receipt"]["sha256"] == report["receipt_sha256"], "WEEKLY_SOURCE_IDENTITY")
    else:
        descriptor = report["inactive_source"]
        require(descriptor["status"] == "CAPTURED_SOURCE_ONLY" and dt.date.fromisoformat(day).weekday() == 6,
                "INACTIVE_SOURCE_HELD")
        url = inactive_url(season, week)
    raw = bound_file(root, descriptor["source"])
    receipt = json.loads(bound_file(root, descriptor["receipt"]))
    require(receipt["status"] == 200 and receipt["url"] == url
            and receipt["sha256"] == descriptor["source"]["sha256"]
            and f'<link rel="canonical" href="{url}"'.encode() in raw, "NFL_ARTICLE_SOURCE")
    issued = issued_at(raw)
    fetched = daily.instant(receipt["fetched_utc"])
    require(daily.instant(report["started_at_utc"]) <= daily.instant(receipt["start_utc"])
            <= fetched <= daily.instant(report["finished_at_utc"]) <= daily.instant(cutoff)
            and daily.instant(issued) <= fetched and daily.instant(cutoff) - fetched <= CAPTURE_TTL,
            "NFL_ARTICLE_CLOCK")
    if kind == "inactive":
        require(daily.instant(issued).astimezone(daily.EASTERN).date().isoformat() == day,
                "INACTIVE_WRONG_DATE")
    return raw, dict(url=url, sha256=receipt["sha256"], issued=issued, fetched=receipt["fetched_utc"],
                     receipt_sha256=descriptor["receipt"]["sha256"])


def _sources(day, inputs, cutoff, evidence):
    op = inputs / "operational"
    schedule, receipt = daily.nfl_source(op, "games.csv", daily.NFL_URL, cutoff=daily.instant(cutoff))
    evidence["schedule_sha256"] = receipt["sha256"]
    with schedule.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["gameday"] == day and r["game_type"] == "REG"]
    require(len({r["game_id"] for r in rows}) == len(rows), "DUPLICATE_SCHEDULE_ID")
    return {r["game_id"]: r for r in rows}


def _capture(day, inputs, evidence):
    root = inputs.parent.parent / "official-status"
    daily.verify_manifest(root, "stage_manifest.json")
    report = daily.read(root / "capture_result.json")
    require(report["schema"] == "sports.daily_nfl_weekly_status_capture.v1"
            and report["action_authority"] is False and report["date"] == day
            and report["run_id"] == os.environ["GITHUB_RUN_ID"]
            and report["run_attempt"] == os.environ["GITHUB_RUN_ATTEMPT"]
            and report["source_code_sha"] == os.environ["GITHUB_SHA"]
            and report["schedule_sha256"] == evidence["schedule_sha256"]
            and report["operational_stage_manifest_sha256"] == daily.digest(inputs.parent / "stage_manifest.json"),
            "NFL_PERSONNEL_RUN_BINDING")
    evidence["weekly_stage_manifest_sha256"] = daily.digest(root / "stage_manifest.json")
    return root, report


def _name(value):
    # This key is only for identifying contradictions, never for promotion.
    base = re.sub(r"[, ]+(?:jr|sr|ii|iii|iv|v)\.?$", "", value.casefold().strip())
    return re.sub(r"[^a-z0-9]", "", base)


def _event(row, schedule, digest, articles, cutoff):
    key = row["event_id"]
    game = schedule[key]
    away, home = game["away_team"], game["home_team"]
    start = dt.datetime.fromisoformat(game["gameday"] + "T" + game["gametime"]).replace(tzinfo=daily.EASTERN)
    d = row["diagnostics"]
    require(key == f'{game["season"]}_{int(game["week"]):02d}_{away}_{home}' and away != home
            and (row["away_team"], row["home_team"]) == (away, home)
            and all(row[k] == d["event"][k] for k in ("event_id", "away_team", "home_team"))
            and daily.instant(row["start_time_utc"]) == start == daily.instant(d["event"]["start_time_utc"])
            and daily.instant(d["cutoff_utc"]) == daily.instant(cutoff) < start
            and d["assimilation"]["schedule_sha256"] == digest,
            "NFL_PERSONNEL_FIXTURE_MISMATCH")
    qbs = d["audit"]["recovered_model"]["context_admission"]["personnel"]["state"]["quarterbacks"]
    require(set(qbs) == {away, home}, "NFL_PERSONNEL_TEAM_KEYS")
    return _review(game, start, articles, cutoff, qbs)


def _review(game, start, articles, cutoff, qbs=None):
    away, home = game["away_team"], game["home_team"]
    teams, reasons = {}, ["STARTERS_UNCONFIRMED"]
    for side, team in (("away", away), ("home", home)):
        qid, name = game[side+"_qb_id"], game.get(side+"_qb_name", "").strip()
        assigned = bool(re.fullmatch(r"00-\d{7}", qid) and game["away_qb_id"] != game["home_qb_id"])
        linked = qbs is not None and assigned and qid == qbs[team].get("id")
        # Schedule matches support contradiction checks in the independent capture.
        # They never establish a native link or starter confirmation.
        comparable = assigned if qbs is None else linked
        info = teams[team] = dict(qb_id=qid, qb_name=name, qb_linked=linked, qb_confirmed=False,
                                  weekly_report="MISSING", designations=None, qb_designations=None,
                                  inactive_players=None, scheduled_qb_inactive=None, scheduled_qb_out=None,
                                  inactive_qb_unresolved=False)
        if not comparable or not _name(name):
            reasons.append(team + ":QB_ID_OR_NAME_UNRESOLVED")
        for kind in ("weekly", "inactive"):
            try:
                require(kind in articles, kind.upper()+"_UNAVAILABLE")
                raw, meta = articles[kind]
                require((int(game["season"]), int(game["week"])) == (meta["season"], meta["week"]),
                        "NFL_ARTICLE_WEEK")
                require_fresh_nfl_edition(meta["issued"], cutoff, start.isoformat())
                if kind == "weekly":
                    players = decode(raw, team, game, meta["url"], meta["issued"])
                    info.update(weekly_report="VERIFIED", designations=players,
                                qb_designations=[p for p in players if p["position"] == "QB"])
                    out = [p for p in info["qb_designations"] if p["report_status"] == "OUT"]
                    if comparable and _name(name) and not out:
                        # This says only that no QB is listed OUT on this complete report.
                        info["scheduled_qb_out"] = False
                    elif comparable and _name(name) and any(_name(p["full_name"]) == _name(name) for p in out):
                        info["scheduled_qb_out"] = True
                        reasons.append(team + ":SCHEDULED_QB_OUT")
                    elif out:
                        reasons.append(team + ":UNRESOLVED_QB_OUT")
                    if info["qb_designations"]:
                        reasons.append(team + ":QB_DESIGNATION_REVIEW")
                else:
                    players = inactive_players(raw, team)
                    info["inactive_players"] = players
                    inactive = [p for p in players if p["position"] == "QB"]
                    if comparable and _name(name) and any(_name(p["name"]) == _name(name) for p in inactive):
                        info["scheduled_qb_inactive"] = True
                        reasons.append(team + ":SCHEDULED_QB_INACTIVE")
                    elif inactive:
                        info["inactive_qb_unresolved"] = True
                        reasons.append(team + ":UNRESOLVED_INACTIVE_QB")
            except ERRORS as exc:
                reasons.append(f"{team}:{kind}:{exc}")
    return dict(status="HOLD", reasons=reasons, teams=teams, qb_confirmed=False,
                weekly_verified=all(t["weekly_report"] == "VERIFIED" for t in teams.values()))


def capture_coverage(day, inputs, folder, report):
    """Retain source-only personnel coverage even when native inference fails."""
    cutoff = report["finished_at_utc"]
    events, articles, errors, evidence = {}, {}, {}, {}
    for kind in ("weekly", "inactive"):
        try:
            raw, meta = _article(folder, report, kind, day, cutoff)
            meta.update(season=report["season"], week=report["week"])
            articles[kind] = raw, meta
        except ERRORS as exc:
            errors[kind] = str(exc)
    try:
        schedule = _sources(day, inputs, cutoff, evidence)
        require(evidence["schedule_sha256"] == report["schedule_sha256"], "NFL_CAPTURE_SCHEDULE")
        ids = [f["event_id"] for f in report["scheduled_fixtures"]]
        require(len(ids) == len(set(ids)) and set(ids) == set(schedule), "NFL_CAPTURE_CENSUS")
    except ERRORS as exc:
        errors["schedule"] = str(exc)
        schedule = {}
    for fixture in report["scheduled_fixtures"]:
        key = fixture["event_id"]
        try:
            game = schedule[key]
            start = dt.datetime.fromisoformat(day + "T" + game["gametime"]).replace(tzinfo=daily.EASTERN)
            away, home = game["away_team"], game["home_team"]
            require(away != home and (away, home) == (fixture["away_team"], fixture["home_team"])
                    and key == f'{report["season"]}_{int(report["week"]):02d}_{away}_{home}'
                    and daily.instant(fixture["start_time_utc"]) == start, "NFL_CAPTURE_FIXTURE")
            require(daily.instant(cutoff) < start, "NFL_CAPTURE_AFTER_START")
            events[key] = _review(game, start, articles, cutoff)
        except ERRORS as exc:
            events[key] = dict(status="HOLD", teams={}, weekly_verified=False,
                               qb_confirmed=False, reasons=[str(exc)])
    return dict(events=events, errors=errors, cutoff_utc=cutoff, action_authority=False,
                starters_confirmed=0, inactive_both_teams=sum(
                    len(e["teams"]) == 2 and all(t["inactive_players"] is not None for t in e["teams"].values())
                    for e in events.values()),
                weekly_verified=sum(e["weekly_verified"] for e in events.values()),
                scheduled=len(report["scheduled_fixtures"]), source_only=True, injury_inputs_consumed=False)


def build_personnel(day, inputs, stage, card):
    """Bind before contract production, preserving all frozen rows regardless of holds."""
    cutoff = card["as_of_utc"]
    evidence, articles, errors, events, schedule = {}, {}, {}, {}, {}
    try:
        schedule = _sources(day, inputs, cutoff, evidence)
        folder, report = _capture(day, inputs, evidence)
        for kind in ("weekly", "inactive"):
            try:
                raw, meta = _article(folder, report, kind, day, cutoff)
                meta.update(season=report["season"], week=report["week"])
                articles[kind] = raw, meta
                evidence[kind] = meta
            except ERRORS as exc:
                errors[kind] = str(exc)
    except ERRORS as exc:
        errors["source"] = str(exc)
    for row in card["forecasts"]:
        key = row["event_id"]
        require(key not in events, "NFL_PERSONNEL_DUPLICATE_EVENT")
        try:
            events[key] = _event(row, schedule, evidence["schedule_sha256"], articles, cutoff)
        except ERRORS as exc:
            events[key] = dict(status="HOLD", reasons=[f"UNVERIFIED:{exc}"], teams={},
                               weekly_verified=False, qb_confirmed=False)
    path = stage / "nfl-personnel.json"
    daily.write(path, dict(schema="sports.nfl.personnel_evidence.v1", date=day, cutoff_utc=cutoff,
                           events=events, sources=evidence, errors=errors, action_authority=False,
                           selected_qb_arm_injury_input_consumed=False, official_units=0))
    return dict(nfl_personnel_path=path.name, nfl_personnel_sha256=daily.digest(path),
                nfl_personnel_holds=len(events),
                nfl_weekly_verified=sum(e["weekly_verified"] for e in events.values()))
