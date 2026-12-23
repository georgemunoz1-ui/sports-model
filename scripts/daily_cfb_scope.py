"""Bound an empty native CFB card to fresh, original FBS source evidence.

The full-season cfbFastR source is the declared census. ESPN's adjacent-day
scoreboards only corroborate it: their default scope is demonstrably limited.
This module neither changes a package/model nor certifies all-college coverage.
"""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlparse

from scripts import daily_card_workflow as d

SCHEMA = "sports.daily_cfb_source_scope.v1"
STATUS = "NO_SCHEDULED_EVENTS_IN_FBS_SOURCE_SCOPE"
SCOPE = "CFBFASTR_CURRENT_SEASON_FBS_V_FBS_SOURCE_SCOPE"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard"
TTL = dt.timedelta(hours=6)


def season(day):
    """Use the fall season for January bowls, as the slate schedule collector does."""
    return day.year - int(day.month <= 2)


def _require(condition, reason):
    if not condition:
        raise ValueError("CFB_SCOPE_" + reason)


def _fresh(value, clock):
    stamp = d.instant(value)
    _require(dt.timedelta(0) <= clock - stamp <= TTL, "SOURCE_CLOCK_NOT_FRESH")
    return stamp


def _tree(root, name):
    root = Path(root)
    _require(root.is_dir() and not root.is_symlink(), "SOURCE_ROOT")
    _require(not any(p.is_symlink() for p in root.rglob("*")), "SYMLINK_REFUSED")
    return d.verify_manifest(root, name)


def _context():
    context = {key: os.environ.get(key, "") for key in
               ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "VALIDATED_ATTEMPT", "GITHUB_SHA")}
    _require(bool(re.fullmatch(r"[1-9][0-9]*", context["GITHUB_RUN_ID"]))
             and bool(re.fullmatch(r"[1-9][0-9]*", context["GITHUB_RUN_ATTEMPT"]))
             and context["GITHUB_RUN_ATTEMPT"] == context["VALIDATED_ATTEMPT"]
             and bool(re.fullmatch(r"[0-9a-f]{40}", context["GITHUB_SHA"])),
             "CURRENT_RUN_CONTEXT_REQUIRED")
    return context


def _bundle(root, kind, day, clock, context):
    root = Path(root)
    artifact = root.parent.parent
    _require(root == artifact / day / kind, "ORIGINAL_BUNDLE_LAYOUT")
    _tree(artifact, "stage_manifest.json")
    _tree(root, "manifest.json")
    receipt = d.read(artifact / "stage_receipt.json")
    _require(receipt.get("schema") == "sports.daily_card_stage.v1"
             and receipt.get("stage") == "raw-" + kind
             and receipt.get("status") == "ACQUIRED"
             and receipt.get("date") == day
             and receipt.get("run_id") == context["GITHUB_RUN_ID"]
             and receipt.get("run_attempt") == context["GITHUB_RUN_ATTEMPT"]
             and receipt.get("code_sha") == context["GITHUB_SHA"]
             and receipt.get("action_authority") is False
             and receipt.get("bundle") == day + "/" + kind
             and receipt.get("bundle_manifest_sha256") == d.digest(root / "manifest.json"),
             "STAGE_CONTEXT_OR_BINDING")
    start = _fresh(receipt["started_at_utc"], clock)
    finish = _fresh(receipt["finished_at_utc"], clock)
    report = d.read(root / "report.json")
    created = _fresh(report["created_at_utc"], clock)
    _require(start <= created <= finish, "STAGE_CLOCK_ORDER")
    _require(report.get("action_authority") is False
             and report.get("source_capture_only") is True, "SOURCE_ATTESTATION")
    binding = {"stage_manifest_sha256": d.digest(artifact / "stage_manifest.json"),
               "stage_receipt_sha256": d.digest(artifact / "stage_receipt.json"),
               "bundle_manifest_sha256": d.digest(root / "manifest.json"),
               "report_sha256": d.digest(root / "report.json"),
               "started_at_utc": start.isoformat(), "finished_at_utc": finish.isoformat()}
    return report, start, created, binding


def _current_schedule(root, report, start, created, day, clock):
    rows = [s for s in report["binary_sources"] if s.get("name") == "cfb_current.parquet"]
    _require(len(rows) == 1, "ONE_CURRENT_SEASON_SOURCE_REQUIRED")
    source = rows[0]
    year = season(dt.date.fromisoformat(day))
    url = ("https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/main/"
           f"schedules/parquet/cfb_schedules_{year}.parquet")
    _require(source.get("status") == "CAPTURED" and source.get("url") == url
             and source.get("path") == "binary/cfb_current.parquet", "CURRENT_SOURCE_IDENTITY")
    path = d.inside(root, source["path"])
    _require(source.get("sha256") == d.digest(path)
             and source.get("expected_sha256") in (None, source["sha256"]), "CURRENT_SOURCE_HASH")
    captured = _fresh(source["retrieved_at_utc"], clock)
    _require(start <= captured <= created, "CURRENT_SOURCE_CLOCK_ORDER")

    import pandas as pd

    frame = pd.read_parquet(path)
    required = {"game_id", "season", "start_date", "start_time_tbd", "completed",
                "home_id", "away_id", "home_team", "away_team", "home_division", "away_division"}
    _require(not frame.empty and required.issubset(frame.columns), "CURRENT_SOURCE_COLUMNS_OR_EMPTY")
    _require(not frame[list(required)].isna().any().any(), "CURRENT_SOURCE_NULL")
    records = frame.to_dict(orient="records")
    ids, matchups, by_day = set(), set(), {}
    fbs_pairs = excluded = 0
    for row in records:
        _require(type(row["season"]) is int and row["season"] == year, "CURRENT_SEASON_AMBIGUITY")
        _require(all(type(row[k]) is int and row[k] > 0 for k in ("game_id", "home_id", "away_id"))
                 and row["home_id"] != row["away_id"], "CURRENT_EVENT_IDENTITY")
        _require(all(isinstance(row[k], str) and row[k].strip()
                     for k in ("home_team", "away_team", "start_date")), "CURRENT_EVENT_LABEL")
        _require(type(row["start_time_tbd"]) is bool and row["start_time_tbd"] is False
                 and type(row["completed"]) is bool, "CURRENT_TIME_TBD_OR_STATUS_AMBIGUITY")
        _require(row["home_division"] in {"fbs", "fcs"}
                 and row["away_division"] in {"fbs", "fcs"}
                 and "fbs" in (row["home_division"], row["away_division"]), "CURRENT_DIVISION_AMBIGUITY")
        kick = d.instant(row["start_date"])
        date = kick.astimezone(d.PACIFIC).date().isoformat()
        identity = (row["home_id"], row["away_id"], kick)
        eid = str(row["game_id"])
        _require(eid not in ids and identity not in matchups, "DUPLICATE_CURRENT_EVENT")
        ids.add(eid)
        matchups.add(identity)
        bucket = by_day.setdefault(date, {"all_ids": [], "fbs_pair_ids": []})
        bucket["all_ids"].append(eid)
        if row["home_division"] == row["away_division"] == "fbs":
            bucket["fbs_pair_ids"].append(eid)
            fbs_pairs += 1
        else:
            excluded += 1
    _require(min(by_day) < day < max(by_day), "CURRENT_SOURCE_DOES_NOT_SPAN_DATE")
    # A same-day row of uncertain/outside scope is also refused, rather than
    # inferring an exclusion from the already empty native package.
    _require(day not in by_day, "CURRENT_DAY_SOURCE_EVENT_PRESENT")
    summary = {"url": url, "path": source["path"], "sha256": source["sha256"],
               "retrieved_at_utc": source["retrieved_at_utc"], "season": year,
               "rows_verified": len(records), "unique_event_ids": len(ids),
               "fbs_v_fbs_rows": fbs_pairs, "outside_fbs_pair_rows": excluded,
               "null_identity_or_date_rows": 0, "tbd_rows": 0,
               "observed_pacific_date_bounds": [min(by_day), max(by_day)],
               "current_day_all_source_rows": 0, "current_day_fbs_v_fbs_rows": 0}
    return summary, by_day


def _espn(root, report, start, created, day, clock, source_days):
    _require(report.get("date") == day and report.get("timezone") == d.PACIFIC.key,
             "OPERATIONAL_DATE_SCOPE")
    dates = {(dt.date.fromisoformat(day) + dt.timedelta(days=i)).strftime("%Y%m%d")
             for i in (-1, 0, 1)}
    selected, seen, events = [], set(), {}
    for row in report["sources"]:
        if row.get("league") != "cfb" or row.get("kind") != "schedule":
            continue
        url = urlparse(row["url"])
        query = parse_qs(url.query)
        stamp = query.get("dates", [""])[0]
        if stamp not in dates:
            continue
        _require(url.scheme + "://" + url.netloc + url.path == ESPN
                 and query == {"dates": [stamp], "limit": ["1000"]}
                 and not url.fragment and stamp not in seen, "ESPN_REQUEST_IDENTITY")
        seen.add(stamp)
        _require(row.get("status") == "CAPTURED" and row.get("http_status") == 200
                 and row.get("parse_status") == "JSON_PARSED"
                 and row.get("final_url") == row["url"], "ESPN_CAPTURE_FAILED")
        requested = _fresh(row["requested_at_utc"], clock)
        retrieved = _fresh(row["retrieved_at_utc"], clock)
        _require(start <= requested <= retrieved <= created, "ESPN_CLOCK_ORDER")
        path = d.inside(root, row["raw_path"])
        _require(row.get("raw_sha256") == d.digest(path)
                 and row["raw_path"] == "raw/" + row["raw_sha256"] + ".json", "ESPN_RAW_HASH")
        body = d.read(path)
        leagues = body.get("leagues", [])
        _require(len(leagues) == 1 and leagues[0].get("slug") == "college-football"
                 and leagues[0].get("season", {}).get("year") == season(dt.date.fromisoformat(day)), "ESPN_SEASON_SCOPE")
        raw_events = body.get("events")
        _require(isinstance(raw_events, list) and len(raw_events) < 1000
                 and not body.get("error") and not body.get("errors"), "ESPN_RESPONSE_AMBIGUITY")
        request_ids = set()
        for event in raw_events:
            eid = str(event["id"])
            _require(bool(re.fullmatch(r"[1-9][0-9]*", eid)) and eid not in request_ids,
                     "ESPN_DUPLICATE_OR_INVALID_ID")
            request_ids.add(eid)
            kick = d.instant(event["date"])
            date = kick.astimezone(d.PACIFIC).date().isoformat()
            _require(event.get("dateValid", True) is True and event.get("timeValid", True) is True,
                     "ESPN_TIME_TBD")
            for competition in event.get("competitions", []):
                _require(competition.get("dateValid", True) is True
                         and competition.get("timeValid", True) is True, "ESPN_TIME_TBD")
                if "date" in competition:
                    _require(d.instant(competition["date"]) == kick, "ESPN_KICKOFF_CONFLICT")
            _require(eid not in events or events[eid] == date, "ESPN_EVENT_CONFLICT")
            events[eid] = date
            _require(date != day, "CURRENT_DAY_ESPN_EVENT_PRESENT")
        selected.append({"url": row["url"], "raw_sha256": row["raw_sha256"],
                         "retrieved_at_utc": row["retrieved_at_utc"], "events_observed": len(raw_events)})
    _require(seen == dates, "ADJACENT_ESPN_CAPTURE_INCOMPLETE")
    comparisons = []
    for stamp in sorted(dates):
        date = dt.datetime.strptime(stamp, "%Y%m%d").date().isoformat()
        source_ids = set(source_days.get(date, {}).get("fbs_pair_ids", []))
        observed = {eid for eid, event_day in events.items() if event_day == date}
        comparisons.append({"date": date, "source_fbs_v_fbs_count": len(source_ids),
                            "espn_events_observed": len(observed),
                            "source_fbs_ids_not_observed_by_espn": sorted(source_ids - observed),
                            "espn_ids_not_in_source_fbs_scope": sorted(observed - source_ids)})
    return {"scope_status": "ESPN_SCOPE_LIMITED", "independent_complete_census": False,
            "current_day_events_observed": 0, "sources": selected,
            "adjacent_pacific_date_comparison": comparisons}


def verify_empty_cfb_scope(recovery, operational, day, *, native_result, clock=None):
    """Return a no-op report only for the current run's unchanged empty native card."""
    clock = clock or d.now()
    d.validate_date(day, clock)
    context = _context()
    _require(native_result.get("native_exit_code") == 0
             and native_result.get("native_scheduled") == 0
             and native_result.get("native_forecast_count") == 0
             and native_result.get("native_incidents") == 0
             and native_result.get("retained_winner_draws_verified") == 0
             and native_result.get("verified_event_ids") == []
             and native_result.get("late_event_ids") == []
             and native_result.get("missing_pregame_ids") == []
             and native_result.get("pit_status") == "PIT_ORDERED"
             and bool(d.SHA.fullmatch(native_result.get("card_sha256", ""))),
             "NATIVE_EMPTY_CARD_REQUIRED")
    recovery, operational = Path(recovery), Path(operational)
    rec, rs, rc, rb = _bundle(recovery, "recovery", day, clock, context)
    op, os_, oc, ob = _bundle(operational, "operational", day, clock, context)
    census, source_days = _current_schedule(recovery, rec, rs, rc, day, clock)
    espn = _espn(operational, op, os_, oc, day, clock, source_days)
    return {"schema": SCHEMA, "status": STATUS, "scope": SCOPE, "date": day,
            "timezone": d.PACIFIC.key, "verified_at_utc": clock.isoformat(),
            "run_id": context["GITHUB_RUN_ID"], "run_attempt": context["GITHUB_RUN_ATTEMPT"],
            "code_sha": context["GITHUB_SHA"], "source_scope_zero_verified": True,
            "independent_full_slate_census_verified": False, "espn_scope_status": "ESPN_SCOPE_LIMITED",
            "native_scheduled": 0, "native_forecast_count": 0,
            "native_card_sha256": native_result["card_sha256"],
            "recovery_artifact_binding": rb, "operational_artifact_binding": ob,
            "current_season_source_census": census, "espn_corroboration": espn,
            "action_authority": False, "official_units": 0, "qualification": "NO_PICK"}
