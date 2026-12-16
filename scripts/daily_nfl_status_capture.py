"""Retain a same-run NFL weekly report independently of the pinned winner process."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import daily_card_workflow as daily
from scripts.capture_nfl_game_status import capture
from scripts.card_admission import bound_file, NFL_EDITION_TTL
from scripts.nfl_official_status import issued_at


def kickoff_checks(games, issued, fetched):
    """Report per-game clock eligibility without granting any team-input clearance."""
    published = daily.instant(issued)
    if published > fetched:
        raise ValueError("NFL_WEEKLY_STATUS_EDITION_OR_CLOCK")
    checks = []
    for game in games:
        start = daily.instant(game["start_time_utc"])
        age = start - published
        reason = ("NFL_WEEKLY_CAPTURE_AFTER_START" if fetched >= start else
                  "NFL_REPORT_EDITION_STALE" if age > NFL_EDITION_TTL else None)
        checks.append({"event_id": game["event_id"], "start_time_utc": game["start_time_utc"],
                       "edition_age_seconds_at_kickoff": age.total_seconds(),
                       "earliest_valid_edition_utc": (start - NFL_EDITION_TTL).isoformat(),
                       "clock_hold": reason})
    return checks


def exit_code(result):
    # Historical source status is measured at fetch. A fresh fetch may still be
    # too old at kickoff. Keep the original evidence and surface every hold.
    if result["status"] == "NO_REGULAR_SEASON_FIXTURES":
        return 0 if result["fixtures"] == [] else 2
    checks = result.get("kickoff_checks", [])
    if result["status"] != "CAPTURED_SOURCE_ONLY" or not checks:
        return 2
    return 2 if any(check["clock_hold"] is not None for check in checks) else 0


def collect(day, inputs, output):
    output.mkdir(parents=True, exist_ok=False)
    run_id, attempt = os.getenv("GITHUB_RUN_ID"), os.getenv("GITHUB_RUN_ATTEMPT")
    result = {"schema": "sports.daily_nfl_weekly_status_capture.v1", "date": day,
              "run_id": run_id, "run_attempt": attempt, "started_at_utc": daily.now().isoformat(),
              "source_code_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "team_availability_completeness_verified": False,
              "weekly_status_input_consumed": False, "corrected_totals_produced": False,
              "action_authority": False}
    try:
        daily.validate_date(day)
        daily.verify_manifest(inputs, "stage_manifest.json")
        stage = daily.read(inputs / "stage_receipt.json")
        if ((stage["date"], stage["stage"], stage["status"], stage["run_id"], stage["run_attempt"], stage["code_sha"])
                != (day, "raw-operational", "ACQUIRED", run_id, attempt, result["source_code_sha"])
                or stage["action_authority"] is not False):
            raise ValueError("NFL_WEEKLY_STATUS_INPUT_STAGE_BINDING")
        root = inputs / day / "operational"
        daily.verify_manifest(root)
        if daily.digest(root / "manifest.json") != stage["bundle_manifest_sha256"]:
            raise ValueError("NFL_WEEKLY_STATUS_BUNDLE_BINDING")
        games, schedule, _, season, _ = daily.nfl_schedule(root, day)
        result.update(operational_stage_manifest_sha256=daily.digest(inputs / "stage_manifest.json"),
                      season=season, schedule_sha256=schedule["sha256"])
        if games:
            weeks = {g["week"] for g in games}
            if len(weeks) != 1:
                raise ValueError("NFL_WEEKLY_STATUS_MULTIPLE_WEEKS")
            week = weeks.pop()
            url = f"https://www.nfl.com/news/nfl-week-{week}-injury-report-{season}-season"
            result.update(week=week, expected_url=url, scheduled_fixtures=games)
            folder = output / "weekly"
            capture(season, week, folder)
            descriptor = daily.read(folder / "manifest.json")
            raw = bound_file(folder, descriptor["source"])
            receipt = json.loads(bound_file(folder, descriptor["receipt"]))
            issued = issued_at(raw)
            fetched = daily.instant(receipt["fetched_utc"])
            if (receipt["url"] != url or receipt["status"] != 200 or receipt["sha256"] != descriptor["source"]["sha256"]
                    or f'<link rel="canonical" href="{url}"'.encode() not in raw
                    or not daily.instant(receipt["start_utc"]) <= fetched <= daily.now()
                    or daily.instant(issued) > fetched):
                raise ValueError("NFL_WEEKLY_STATUS_EDITION_OR_CLOCK")
            fresh = fetched - daily.instant(issued) <= NFL_EDITION_TTL
            result.update(status="CAPTURED_SOURCE_ONLY" if fresh else "HELD_STALE_EDITION",
                          kickoff_checks=kickoff_checks(games, issued, fetched),
                          issued_at_utc=issued, requested_at_utc=receipt["start_utc"], fetched_at_utc=receipt["fetched_utc"],
                          source_sha256=descriptor["source"]["sha256"], receipt_sha256=descriptor["receipt"]["sha256"],
                          fixtures=[{"event_id": g["event_id"], "start_time_utc": g["start_time_utc"],
                                     "captured_before_scheduled_start": fetched < daily.instant(g["start_time_utc"])}
                                    for g in games])
        else:
            result.update(status="NO_REGULAR_SEASON_FIXTURES", fixtures=[])
    except Exception as exc:
        result.update(status="HELD_SOURCE_UNVERIFIED", reason=f"{type(exc).__name__}: {exc}")
    descriptor_path = output / "weekly/manifest.json"
    if descriptor_path.is_file():
        result.update(descriptor="weekly/manifest.json", descriptor_sha256=daily.digest(descriptor_path))
    result["finished_at_utc"] = daily.now().isoformat()
    daily.write(output / "capture_result.json", result)
    daily.write(output / "stage_manifest.json", daily.manifest(output, "stage_manifest.json"))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = collect(args.date, args.inputs, args.output)
    print(json.dumps(result))
    raise SystemExit(exit_code(result))
