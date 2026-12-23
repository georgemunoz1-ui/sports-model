"""Supplemental schedule checks and evidence for native CBB, CFB and NFL runs.

This path has no market reader. Never rewrite a pinned package, an NCAA
admission proof, or an nflverse weekly state. A second rendering of the same
provider is a consistency check, not independent evidence of correctness.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts import capture_source_schedules as schedules


PACIFIC = ZoneInfo("America/Los_Angeles")
ERRORS = (KeyError, ValueError, TypeError, IndexError, OSError, OverflowError, AttributeError, ImportError)


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _read(path):
    return json.loads(path.read_bytes())


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _unique(rows, field):
    by_id = {str(r[field]): r for r in rows}
    _require(len(by_id) == len(rows), "DUPLICATE_" + field)
    return by_id


def _source(root, league, day, now):
    path = Path(root) / "schedule"
    report = _read(path / "report.json")
    _require(report["schema"] == "research.source_schedules.v1" and report["forecast_input"] is False
             and report["parser_sha256"] == _sha(Path(schedules.__file__)), "SCAN_PARSER_BINDING")
    source, = [s for s in report["sources"] if s["league"] == league]
    date = dt.date.fromisoformat(day)
    url = schedules.routes(date)[league]
    _require(source["url"] == source["final_url"] == url and source["http"] == 200
             and source["date_et"] == day and source["file"] == league + ".raw"
             and source["status"] in ("PARSED", "NO_MATCHED_FIXTURES"), "SCAN_ROUTE_OR_STATUS")
    raw = path / source["file"]
    _require(raw.resolve().parent == path.resolve() and _sha(raw) == source["sha256"], "SCAN_RAW_DIGEST")
    _require(0 <= (now - schedules.clock(source["retrieved_utc"])).total_seconds() <= 21600, "SCAN_CLOCK")
    data = raw.read_bytes()
    rows = schedules.parse(data, league, date)
    _require(rows == source["events"] and bool(rows) == (source["status"] == "PARSED"), "SCAN_REPLAY")
    selected = [e for e in rows if schedules.clock(e["start_utc"]).astimezone(PACIFIC).date() == date]
    return source, _unique(selected, "provider_id"), data, _sha(path / "report.json")


def _cbb_pair(root, event, cache):
    key = event["ncaa_scoreboard_sha256"]
    if key not in cache:
        path = root / "raw" / (key + ".json")
        _require(path.resolve().parent == (root / "raw").resolve() and _sha(path) == key, "CBB_RAW")
        cache[key] = _unique(_read(path)["data"]["contests"], "contestId")
    game = cache[key][str(event["ncaa_contest_id"])]
    teams = {team["isHome"]: team["seoname"] for team in game["teams"]}
    _require(len(game["teams"]) == 2 and event["tip_accepted"] is True and
             event["candidate_contest_ids"] == [event["ncaa_contest_id"]] and
             int(game["startTimeEpoch"]) == schedules.clock(event["ncaa_start_time_utc"]).timestamp(),
             "CBB_IDENTITY_OR_TIP")
    return teams[False], teams[True]


def preflight(league, day, scan_root, output, *, games=None, package=None):
    """Compare the date-specific independent capture to the native fixture set before inference."""
    league, day = league.upper(), str(day)
    now = dt.datetime.now(dt.timezone.utc)
    pre = dict(schema="research.college_football_schedule_preflight.v1", league=league, date=day,
               checked_at_utc=now.isoformat(), checker_sha256=_sha(Path(__file__)), status="UNAVAILABLE",
               events=[], scan_as_model_input=False, action_authority=False, schedule_complete=None,
               model_features_changed=False, matched_count=0, block_inference=False)
    try:
        source, index, raw, report_hash = _source(scan_root, league, day, now)
        pre.update(source_sha256=source["sha256"], source_url=source["url"],
                   retrieved_utc=source["retrieved_utc"], report_sha256=report_hash)
        if league == "CBB":
            recon = Path(output) / "reconciliation"
            coverage = recon / "coverage.json"
            pre["coverage_sha256"] = _sha(coverage)
            _require(pre["coverage_sha256"] == _read(recon / "manifest.json")["coverage_sha256"], "CBB_COVERAGE")
            games = _read(coverage)["events"]
            cache = {}
        elif league == "CFB":
            import pyarrow.parquet as pq
            pkg = package if isinstance(package, dict) else _read(Path(package))
            games = [e for e in pkg["events"] if e["slate_date"] == day]
            # Request identity, phase and venue only. Never read current-event points or ratings.
            columns = ["game_id", "home_team", "away_team", "conference_game", "neutral_site", "season_type", "week"]
            fixtures = _unique(pq.read_table(io.BytesIO(raw), columns=columns).to_pylist(), "game_id")
        else:
            _require(league == "NFL" and games is not None, "NATIVE_FIXTURES_REQUIRED")
        native = _unique(games, "event_id")
        pre["checked_count"] = len(native)
        for eid, event in native.items():
            key = str(event.get("ncaa_contest_id") if league == "CBB" else eid.removeprefix("CFB:"))
            obs = index.pop(key, None)
            comparison = dict(event_id=eid, provider_id=key, status="UNMATCHED")
            pre["events"].append(comparison)
            if not obs:
                continue
            start = schedules.clock(event["start_time_utc"])
            try:
                if league == "CBB":
                    pair = _cbb_pair(recon, event, cache)
                    start = schedules.clock(event["ncaa_start_time_utc"])
                    deadline = min(start, schedules.clock(event["start_time_utc"]))
                    _require(deadline == schedules.clock(event["pregame_cutoff_utc"]), "CBB_CUTOFF")
                    comparison.update(deadline_utc=deadline.isoformat(), coverage_row_sha256=_digest(event))
                else:
                    pair = event["away_team"], event["home_team"]
                if league == "CFB":
                    f = fixtures[key]
                    _require(f["season_type"] == "regular" and f["week"] >= 2, "CFB_OUTSIDE_REGULAR_SCOPE")
                    _require(all(f[k] == event[k] for k in columns[1:] if k != "season_type"), "CFB_CONTEXT_MISMATCH")
                    comparison["context"] = {k: f[k] for k in ("week", "neutral_site", "conference_game")}
                else:
                    _require(pair == (obs["away"], obs["home"]), "TEAM_ORIENTATION")
                _require(start == schedules.clock(obs["start_utc"]), "START_MISMATCH")
                comparison.update(status="MATCHED", start_utc=obs["start_utc"])
            except ERRORS as exc:
                comparison.update(status="REVIEW", reason=str(exc)[:120])
        pre["unmatched_provider_ids"] = sorted(index)
        pre["matched_count"] = sum(x["status"] == "MATCHED" for x in pre["events"])
        # A missing secondary row or an Eastern boundary is not a positive contradiction.
        pre["block_inference"] = any(x.get("reason") in {
            "TEAM_ORIENTATION", "START_MISMATCH", "CFB_CONTEXT_MISMATCH",
            "CFB_OUTSIDE_REGULAR_SCOPE", "CBB_CUTOFF"
        } for x in pre["events"])
        pre["status"] = ("MATCHED" if native and not index and all(
            x["status"] == "MATCHED" for x in pre["events"]) else "REVIEW")
    except ERRORS as exc:
        pre.update(reason=str(exc)[:150])
    return pre


def _native_context(league, day, output, card, result):
    if league == "CBB":
        path = output / "verification.json"
        verify = _read(path)
        _require(verify["status"] == "PASS" and verify["card_sha256"] == result["card_sha256"]
                 and verify["forecasts_replayed"] == len(result["verified_event_ids"])
                 and card["input_manifest_sha256"] == _sha(output / "inputs/manifest.json")
                 and card["reconciliation_coverage_sha256"] == _sha(output / "reconciliation/coverage.json")
                 and card["reconciliation_manifest_sha256"] == _sha(output / "reconciliation/manifest.json"),
                 "CBB_REPLAY_BINDING")
        manifest = _read(output / "inputs/manifest.json")
        history = [x for x in manifest["entries"] if x["kind"] == "history"]
        _require(history and all(Path(x["file"]).name == x["file"]
                                 and _sha(output / "inputs" / x["file"]) == x["sha256"]
                                 and schedules.clock(x["retrieved_at_utc"]) <= schedules.clock(card["as_of_utc"])
                                 for x in history), "CBB_HISTORY_BINDING")
        coverage = _read(output / "reconciliation/coverage.json")
        return dict(verification_sha256=_sha(path), history_games_sha256=card["history_games_sha256"],
                    historical_sources=history, input_manifest_sha256=card["input_manifest_sha256"]), (
                        _unique(coverage["events"], "event_id"))
    _require(card["pit_provenance"]["source_attestation"]["status"] == "RAW_BYTES_AND_RECEIPTS_VERIFIED",
             "NATIVE_ATTESTATION")
    if league == "CFB":
        path = output / "packages/cfb/package.json"
        _require(_sha(path) == result["package_sha256"], "CFB_PACKAGE_HASH")
    else:
        path = output / "card/event_package.json"
        report = _read(output / "card/fresh_run_receipt.json")
        _require(report["forecast_consumption_verified"] is True and report["requested_date"] == day
                 and report["card_sha256"] == result["card_sha256"] and report["package_sha256"] == _sha(path)
                 and report["state_id"] == result["state_id"], "NFL_CONSUMPTION_RECEIPT")
    pkg = _read(path)
    url = schedules.routes(dt.date.fromisoformat(day))[league]
    src, = [r for r in pkg["source_fetches"] if r["source"] == url]
    _require(0 <= (schedules.clock(card["as_of_utc"]) - schedules.clock(src["fetched_at_utc"])).total_seconds()
             <= 21600, "NATIVE_SOURCE_CLOCK")
    return dict(package_sha256=_sha(path), source_sha256=src["sha256"], source_url=url,
                fetched_at_utc=src["fetched_at_utc"]), pkg


def _bind(league, row, output, card, ctx, pkg):
    x, eid = row["model_input_snapshot"], row["event_id"]
    _require(x and _digest(x) == row["input_snapshot_hash"], "FEATURE_HASH")
    if league == "CBB":
        proof = row["schedule_reconciliation"]
        official = pkg[eid]
        _require(proof["reconciliation_record_sha256"] == _digest(official)
                 and proof["ncaa_contest_id"] == official["ncaa_contest_id"]
                 and proof["coverage_sha256"] == card["reconciliation_coverage_sha256"]
                 and proof["capture_manifest_sha256"] == card["reconciliation_manifest_sha256"]
                 and row["model_state_config_hash"] == _digest(card["model"])
                 and x["state_sha256"] == card["state_sha256"] and eid == "CBB:" + str(x["id"])
                 and schedules.clock(card["generated_at_utc"]) < schedules.clock(proof["pregame_cutoff_utc"]),
                 "CBB_MODEL_OR_DEADLINE")
        return dict(ncaa_admission=proof, ncaa_scoreboard_sha256=official["ncaa_scoreboard_sha256"],
                    home_state=x["home_state"], away_state=x["away_state"],
                    neutral=x["neutral"], state_sha256=x["state_sha256"])
    event, = [e for e in pkg["events"] if e["event_id"] == eid]
    _require(all(row[k] == event[k] for k in ("home_team", "away_team", "start_time_utc")), "EVENT_IDENTITY")
    if league == "CFB":
        from models.current.cfb import feature_row
        _require(pkg["model_sha256"] == _digest(dict(model=pkg["fitted_model"], state=pkg["team_state"],
                                                     parameters=pkg["parameters"]))
                 and row["diagnostics"]["package_sha256"] == ctx["package_sha256"]
                 and row["model_state_config_hash"] == pkg["model_sha256"]
                 and x == feature_row(pkg["team_state"], event, pkg["parameters"]), "CFB_FEATURE_REPLAY")
        return dict(features=x, current_finals_assimilated=pkg["model_lineage"]["current_finals_assimilated"])
    receipt = _read(output / "card/fresh_run_receipt.json")
    trace, = [t for t in receipt["inference_traces"] if t["event_id"] == eid]
    _require(all(trace[k] == row[k] for k in ("input_snapshot_hash", "model_id", "model_state_config_hash"))
             and pkg["model_digest"] == row["model_state_config_hash"]
             and row["diagnostics"]["assimilation"]["state_id"] == receipt["state_id"]
             and x == row["diagnostics"]["features"], "NFL_TRACE")
    return dict(features=x, state_id=receipt["state_id"], draw_manifest_sha256=trace["draw_manifest_sha256"])


def evidence(pre, output, result):
    """Read back only already-verified native results. Never coerce unavailable data to zero."""
    league, day, output = pre["league"], pre["date"], Path(output)
    report = dict(schema="research.college_football_native_evidence.v1", status="UNAVAILABLE",
                  league=league, date=day, preflight_sha256=_digest(pre), verified_count=0,
                  scan_as_model_input=False, action_authority=False, events=[])
    try:
        ids = result.get("verified_event_ids", [])
        _require(ids, "NO_VERIFIED_NATIVE_EVENTS")
        _require(not pre.get("block_inference"), "SCHEDULE_CONFLICT")
        path = output / ("native/card.json" if league == "CBB" else "card/diagnostic_card.json")
        _require(_sha(path) == result["card_sha256"], "CARD_HASH")
        card = _read(path)
        _require(card["league"].upper() == league and card.get("date", card.get("card_date")) == day,
                 "CARD_SCOPE")
        ctx, pkg = _native_context(league, day, output, card, result)
        report.update(native=ctx, card_sha256=result["card_sha256"], cutoff_utc=card["as_of_utc"])
        # A scan retrieved after a native cutoff cannot justify original numerical use.
        report["scan_observed_by_native_cutoff"] = bool(pre.get("retrieved_utc") and
            schedules.clock(pre["retrieved_utc"]) <= schedules.clock(card["as_of_utc"]))
        if ctx.get("source_sha256") and pre.get("source_sha256"):
            report["scan_bytes_equal_native_capture"] = ctx["source_sha256"] == pre["source_sha256"]
        rows = _unique(card["forecasts"], "event_id")
        _require(len(set(ids)) == len(ids), "DUPLICATE_VERIFIED_EVENT")
        for eid in ids:
            try:
                row = rows[eid]
                _require(row["forecast_status"] == "FORECAST_GENERATED" and
                         schedules.clock(card["generated_at_utc"]) < schedules.clock(row["start_time_utc"]),
                         "LATE_OR_HELD")
                inputs = _bind(league, row, output, card, ctx, pkg)
                report["events"].append(dict(event_id=eid, status="NATIVE_VERIFIED", inputs=inputs,
                    input_snapshot_hash=row["input_snapshot_hash"], model_state_config_hash=row["model_state_config_hash"]))
            except ERRORS as exc:
                report["events"].append(dict(event_id=eid, status="UNAVAILABLE", reason=str(exc)[:150]))
        n = sum(e["status"] == "NATIVE_VERIFIED" for e in report["events"])
        report.update(verified_count=n, status="NATIVE_VERIFIED" if n == len(ids) else "PARTIAL" if n else "UNAVAILABLE")
    except ERRORS as exc:
        report.update(reason=str(exc)[:150])
    return report
