"""Independent UTC timer entry point. Read only unless explicitly armed for one date."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import urlencode

from scripts.forecast_control_audit import PACIFIC, REPO, UTC, instant, slot, watch


def now():
    return datetime.now(UTC)


def api(route):
    return json.loads(subprocess.check_output(
        ["gh", "api", "repos/" + REPO + "/" + route], timeout=20))


def evaluate(as_of, runs):
    if as_of.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    day = as_of.astimezone(PACIFIC).date()
    due = slot(day)
    if due.astimezone(PACIFIC).date() != day:
        raise ValueError("CLOCK_OR_SLOT_INVALID")
    clock = watch(day, as_of, runs, 15)
    seen = []
    for r in runs:
        if r["head_branch"] != "main" or r["event"] not in ("schedule", "workflow_dispatch"):
            continue
        created = instant(r["created_at"])
        if created > as_of:
            raise ValueError("FUTURE_RUN")
        if created.astimezone(PACIFIC).date() == day or r["status"] != "completed":
            seen.append(r["id"])
    # Never infer GitHub schedule success from the recovery request.
    window = due + timedelta(minutes=6) <= as_of < due + timedelta(minutes=13)
    return dict(clock, existing_producer_ids=seen, fallback_window=window,
                fallback_possible=window and not seen, registration_verified=False,
                delivery_verified=False, action_authority=False)


def inspect():
    # Include unfinished producers from the prior day. Refuse incomplete pagination.
    start = now()
    query = urlencode({"branch": "main", "per_page": 100,
                       "created": ">=" + (start - timedelta(days=2)).isoformat()})
    page = api("actions/workflows/daily-card.yml/runs?" + query)
    runs = page["workflow_runs"]
    if type(page["total_count"]) is not int or len(runs) != page["total_count"] or len(runs) >= 100:
        raise ValueError("INCOMPLETE_RUN_INVENTORY")
    if any(r.get("path") != ".github/workflows/daily-card.yml" or
           r.get("head_branch") != "main" or not r.get("id") for r in runs):
        raise ValueError("RUN_IDENTITY")
    result = evaluate(now(), runs)
    if result["day"] != str(start.astimezone(PACIFIC).date()):
        raise ValueError("SLATE_ROLLOVER")
    return result


def request(day, state):
    """One external writer only. The persistent claim survives network ambiguity."""
    if not inspect()["fallback_possible"]:
        raise ValueError("RECOVERY_UNAVAILABLE")
    reviewed = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=10).strip()
    if api("branches/main")["commit"]["sha"] != reviewed:
        raise ValueError("MAIN_MOVED")
    if subprocess.check_output(["git", "status", "--porcelain"], timeout=10):
        raise ValueError("UNCLEAN_WATCHDOG_CHECKOUT")
    result = inspect()
    if not result["fallback_possible"] or result["day"] != day:
        raise ValueError("RECOVERY_UNAVAILABLE")
    with (state / (day + ".claim")).open("x") as file:
        json.dump(dict(result, commit=reviewed), file)
        file.flush()
        os.fsync(file.fileno())
    last = evaluate(now(), [])
    if not last["fallback_window"] or last["day"] != day:
        raise ValueError("RECOVERY_WINDOW_CLOSED")
    subprocess.run(["gh", "workflow", "run", "daily-card.yml", "--repo", REPO,
                    "--ref", "main", "-f", "date=" + day], check=True, timeout=20)
    return dict(result, fallback_requested=True, fallback_possible=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized-recovery-date")
    parser.add_argument("--state", type=Path)
    args = parser.parse_args()
    if args.authorized_recovery_date:
        if not args.state or not args.state.is_dir():
            parser.error("A persistent single-writer state directory is required")
        result = request(args.authorized_recovery_date, args.state)
    else:
        result = inspect()
    print(json.dumps(result, sort_keys=True))
    # A recovery can never silence an absent scheduled start.
    if result["status"] != "START_OBSERVED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
