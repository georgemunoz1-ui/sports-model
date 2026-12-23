"""Bind official NBA designations to active NBA IDs and census native training inputs.

The two sources are different contracts. No NBA ID is converted to an ESPN ID.
The history audit screens archived inputs only. It never fits or scores a model.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata

from models.common.discrete_research import stamp
from models.current import availability as native
from scripts import research_coverage_readback as stage
from scripts.source_model_enrichment import NBA, SIDES

PLAYERS = "https://www.nba.com/players"
# Official team IDs corroborated by the NBA player directory. Keep these separate
# from ESPN's numeric namespaces, including during the schedule cross-check.
TEAM_IDS = {
    "ATL": 1610612737, "BOS": 1610612738, "BKN": 1610612751, "CHA": 1610612766,
    "CHI": 1610612741, "CLE": 1610612739, "DAL": 1610612742, "DEN": 1610612743,
    "DET": 1610612765, "GSW": 1610612744, "HOU": 1610612745, "IND": 1610612754,
    "LAC": 1610612746, "LAL": 1610612747, "MEM": 1610612763, "MIA": 1610612748,
    "MIL": 1610612749, "MIN": 1610612750, "NOP": 1610612740, "NYK": 1610612752,
    "OKC": 1610612760, "ORL": 1610612753, "PHI": 1610612755, "PHX": 1610612756,
    "POR": 1610612757, "SAC": 1610612758, "SAS": 1610612759, "TOR": 1610612761,
    "UTA": 1610612762, "WAS": 1610612764,
}
CODES = {v: k for k, v in NBA.items()}
FIELDS = ("event_id", "home_id", "away_id", "home_team", "away_team", "start_time_utc")


def producer():
    if os.getenv("GITHUB_ACTIONS") != "true":
        return {"execution": "local"}
    run, attempt, sha = (os.getenv(k, "") for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA"))
    stage.need(run.isdecimal() and attempt.isdecimal() and re.fullmatch("[a-f0-9]{40}", sha),
               "NBA_ROSTER_PRODUCER")
    return dict(execution="github_actions", run_id=run, run_attempt=attempt, commit=sha)


def verify_stage(root, saved):
    """A standalone directory has no independent proof of hosted execution."""
    receipt_path = root.parent / "stage_receipt.json"
    if not receipt_path.exists() or "roster" not in saved["sources"]:
        return
    meta = saved["sources"]["roster"]["producer"]
    stage.need(meta.get("execution") == "github_actions", "NBA_ROSTER_STAGE")
    receipt, _ = stage.receipt(root.parent, "nba", stage.read(receipt_path)["date"],
                               meta["run_id"], meta["run_attempt"], meta["commit"])
    stage.need(receipt["source_bundle"] == root.name + "/bundle.json"
               and stamp(receipt["started_at_utc"]) <= stamp(saved["sources"]["index"]["retrieved_utc"])
               <= stamp(saved["cutoff_utc"]) <= stamp(receipt["finished_at_utc"]), "NBA_ROSTER_STAGE")


def name_key(s):
    # The bulletin drops some accents. Keep exact spelling, punctuation, order
    # and suffixes, and refuse collisions even if one form is an exact match.
    stage.need(isinstance(s, str) and s.strip(), "NBA_NAME")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def index_players(raw, season):
    tag, = re.findall(rb'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    rows = json.loads(tag)["props"]["pageProps"]["players"]
    lookup, seen, teams = defaultdict(list), set(), set()
    for row in rows:
        if row["ROSTER_STATUS"] != 1:
            continue
        code, pid = row["TEAM_ABBREVIATION"], row["PERSON_ID"]
        stage.need(code in NBA and row["TEAM_ID"] == TEAM_IDS[code]
                   and row["TEAM_CITY"] + " " + row["TEAM_NAME"] == NBA[code], "NBA_ROSTER_TEAM")
        stage.need(row["TO_YEAR"] == str(season) and row["HISTORIC"] is False
                   and row["IS_DEFUNCT"] == 0 and type(row["ROSTER_STATUS"]) is int,
                   "NBA_ROSTER_SEASON_OR_STATUS")
        stage.need(type(pid) is int and pid > 0 and pid not in seen, "NBA_ROSTER_DUPLICATE_ID")
        seen.add(pid)
        teams.add(code)
        last, first = row["PLAYER_LAST_NAME"], row["PLAYER_FIRST_NAME"]
        key = name_key(last) + ", " + name_key(first)
        lookup[code, key].append((pid, last + ", " + first))
    stage.need(teams == set(NBA), "NBA_ROSTER_TEAM_CENSUS")
    return lookup, len(seen)


def check_event(root, item, cutoff):
    """Verify home/away, event clock and provider IDs without borrowing player status."""
    event = item["event"]
    eid = event["event_id"]
    stage.need(re.fullmatch(r"NBA:[1-9][0-9]*", eid) and stamp(event["start_time_utc"]) > cutoff,
               "NBA_PREGAME_EVENT")
    meta = native.load(root, item["team_report"])
    url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={eid[4:]}"
    stage.need(meta["http_status"] == 200 and meta["url"] == meta["final_url"] == url
               and dt.timedelta(0) <= cutoff - stamp(meta["retrieved_at_utc"]) <= native.CAPTURE_TTL,
               "NBA_EVENT_RECEIPT")
    header = native.load(root, meta["response"])["header"]
    game, = header["competitions"]
    stage.need(str(header["id"]) == eid[4:] and header["league"]["abbreviation"].upper() == "NBA"
               and stamp(game["date"]) == stamp(event["start_time_utc"])
               and game["status"]["type"]["state"] == "pre" and len(game["competitors"]) == 2,
               "NBA_EVENT_IDENTITY")
    teams = {r["homeAway"]: (str(r["team"]["id"]), r["team"]["displayName"]) for r in game["competitors"]}
    stage.need(teams == {s: (str(event[s + "_id"]), event[s + "_team"]) for s in SIDES}
               and str(event["home_id"]) != str(event["away_id"]) and event["home_team"] != event["away_team"],
               "NBA_EVENT_TEAMS")
    return meta["response"]["sha256"]


def link_team(team, section, labels, lookup):
    code = CODES[team]
    result = {"team_id": TEAM_IDS[code], "section": section["status"], "players": [], "unmatched": []}
    seen = set()
    for name, status in labels:
        options = lookup.get((code, name_key(name)), [])
        if len(options) != 1 or options[0][0] in seen:
            reason = "NO_TEAM_MATCH" if not options else "AMBIGUOUS_OR_DUPLICATE"
            result["unmatched"].append({"designation": status, "reason": reason,
                                        "label_sha256": hashlib.sha256(name.encode()).hexdigest()})
            continue
        pid, original = options[0]
        seen.add(pid)
        result["players"].append({"nba_player_id": pid, "designation": status,
                                  "match": "EXACT" if name == original else "ACCENT_NORMALIZED"})
    stage.need(dict(Counter(s for _, s in labels)) == section.get("observed_designations", {}),
               "NBA_SECTION_COUNT")
    return result


def readiness(root, sources, items, cutoff, parsed, labels):
    """A complete pair means pre-tip identity evidence only, never availability clearance."""
    idx, pdf, roster = (sources[key] for key in ("index", "report", "roster"))
    stage.need(roster["url"] == PLAYERS and roster["status"] == 200
               and stamp(idx["retrieved_utc"]) <= stamp(pdf["retrieved_utc"]) <= stamp(roster["retrieved_utc"]) <= cutoff
               and cutoff - stamp(idx["retrieved_utc"]) <= native.CAPTURE_TTL, "NBA_ROSTER_RECEIPT")
    local = cutoff.astimezone(stage.PT)
    season = local.year - int(local.month < 7)
    lookup, active = index_players(native.raw(root, roster["response"]), season)
    rows, reasons, matches = {}, Counter(), Counter()
    for eid, item in items.items():
        row = rows[eid] = {"status": parsed[eid]["status"]}
        if row["status"] in {"BOTH_TEAM_SECTIONS", "INCOMPLETE_TEAM_SECTIONS"}:
            try:
                event = item["event"]
                stage.need(event["event_id"] == eid, "NBA_WRONG_EVENT")
                row["event_source_sha256"] = check_event(root, item, cutoff)
                for s in SIDES:
                    team = link_team(event[s + "_team"], parsed[eid][s], labels[eid][s], lookup)
                    row[s] = team
                    if team["unmatched"]:
                        row["status"] = "PLAYER_ID_HOLD"
                    matches.update(p["match"] for p in team["players"])
                    matches["unmatched"] += len(team["unmatched"])
                if row["status"] == "BOTH_TEAM_SECTIONS":
                    row["status"] = "BOTH_TEAM_IDENTITIES_VERIFIED"
            except (OSError, TypeError, KeyError, ValueError, AttributeError) as exc:
                row.update(status="EVENT_HOLD", reason=str(exc))
        reasons[row["status"]] += 1
    return dict(schema="sports.nba_identity_evidence.v1", season_start_year=season, active_players=active,
                roster_sha256=roster["response"]["sha256"], report_sha256=pdf["response"]["sha256"],
                observed_at_utc=cutoff.isoformat(), events=rows, coverage=dict(reasons), matches=dict(matches),
                numerical_use=False, accepted_by_native_fit=False, action_authority=False)


def native_history(roots):
    """Replay archived pre-tip inputs against the existing fit's unchanged source gate.

    Deduplicate identical stage copies, reject conflicting attempts for one event.
    A fresh report still needs a verified parent and final before it can train.
    """
    summary, by_trigger = Counter(), defaultdict(Counter)
    seen, runs, events = {}, [], {}
    for root in roots:
        raw = stage.read(root / "stage_receipt.json")
        key = (str(raw["run_id"]), str(raw["run_attempt"]))
        receipt, manifest = stage.receipt(root, "nba", raw["date"], *key, raw["code_sha"])
        digest = stage.digest(root / "stage_manifest.json")
        if key in seen:
            stage.need(seen[key] == digest, "NBA_CONFLICTING_STAGE")
            continue
        seen[key] = digest
        trigger = receipt["producer"]["trigger"]
        runs.append(dict(run_id=key[0], attempt=key[1], trigger=trigger, manifest_sha256=digest,
                         code_sha=receipt["code_sha"], date=receipt["date"]))
        stage.need(receipt["source_bundle"] == "availability/bundle.json", "NBA_HISTORY_BUNDLE")
        bundle = stage.read(stage.member(root, receipt["source_bundle"], manifest))
        package = stage.read(stage.member(root, "packages/nba/package.json", manifest))
        cutoff = stamp(bundle["evaluated_utc"])
        stage.need(package["league"] == bundle["league"] == "nba" and
                   stamp(receipt["started_at_utc"]) <= cutoff <= stamp(receipt["finished_at_utc"]),
                   "NBA_HISTORY_CLOCK")
        scheduled = [e for e in package["events"] if e["slate_date"] == receipt["date"]]
        stage.need(len(scheduled) == len(bundle["events"]) and
                   {e["event_id"] for e in scheduled} == set(bundle["events"]), "NBA_HISTORY_CENSUS")
        for event in scheduled:
            eid = event["event_id"]
            item = bundle["events"][eid]
            stage.need(eid not in events and item["event"] == {k: event[k] for k in FIELDS}
                       and stamp(event["start_time_utc"]).astimezone(stage.PT).date().isoformat() == receipt["date"],
                       "NBA_HISTORY_DUPLICATE_OR_IDENTITY")
            try:
                stage.need(receipt["date"] != "2026-12-06", "DEC06_EXCLUDED_FROM_AVAILABILITY_FIT")
                native.report_features(root / "availability", dict(item, league="nba"), bundle["evaluated_utc"])
                reason = "SOURCE_VERIFIED_PARENT_AND_FINAL_REQUIRED"
            except (OSError, KeyError, ValueError, TypeError) as exc:
                reason = str(exc)
            summary[reason] += 1
            by_trigger[trigger][reason] += 1
            events[eid] = dict(run_id=key[0], attempt=key[1], reason=reason, cutoff=bundle["evaluated_utc"],
                               team_report_sha256=(item.get("team_report") or {}).get("sha256"))
    passed = summary["SOURCE_VERIFIED_PARENT_AND_FINAL_REQUIRED"]
    return dict(runs=runs, events=events, by_trigger=by_trigger, distinct_games=len(events), reasons=summary,
                native_source_passed=passed, training_eligible_upper_bound=passed,
                verified_training_cases=0 if events and not passed else None, fit_executed=False,
                enrolled_fits=len(native.ENROLLED_FITS["nba"]), action_authority=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, nargs="+", required=True)
    print(json.dumps(native_history(parser.parse_args().history), sort_keys=True))
