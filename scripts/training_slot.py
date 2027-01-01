"""One Pacific training producer. No registry writes or dependency on the daily card."""
from datetime import date, datetime, time, timedelta
import json
import os
import re
from urllib.parse import urlencode

from scripts.check_training_capture import (
    FLOW, JOB, PATH, PT, REPO, REPO_ID, ROOT, UTC, github_reader, instant, inventory, require,
)

TRIGGERS = {"17 7 * * *": 17, "29 7 * * *": 29}


def in_window(now, day):
    require(now.utcoffset() is not None, "NAIVE_CLOCK")
    local = now.astimezone(PT)
    return local.date() == day and time(7, 17) <= local.time() < time(7, 55)


def season_in_window(day, now=None):
    """Reject late scheduled pulls and return the NBA release end year."""
    target = date.fromisoformat(day)
    require(in_window(now or datetime.now(UTC), target), "TIMING_HOLD")
    return target.year + int(target.month >= 10)


def already_started(run, get):
    """A failed or interrupted producer also consumes its date. Never retry a partial write."""
    rid, n = run["id"], run["run_attempt"]
    require(type(n) is int and 1 <= n <= 3, "ATTEMPT_INVENTORY")
    if run["status"] in {"queued", "pending", "waiting", "requested"} and n == 1:
        return False  # blocked by workflow-level concurrency until this run exits
    require(run["status"] == "completed", "OTHER_RUN_UNSETTLED")
    for attempt in range(1, n + 1):
        jobs = inventory(get(f"{ROOT}/actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100"), "jobs")
        if not jobs and run["conclusion"] == "cancelled" and attempt == 1:
            continue
        require(all(j["run_id"] == rid and j["run_attempt"] == attempt and
                    j["head_sha"] == run["head_sha"] and j["status"] == "completed" for j in jobs),
                "JOB_IDENTITY")
        producers = [j for j in jobs if j["name"] == JOB]
        require(len(producers) == 1, "PRODUCER_INVENTORY")
        if producers[0]["conclusion"] != "skipped":
            return True
    return False


def decide(get, env, now):
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REF"] == "refs/heads/main" and
            env["GITHUB_EVENT_NAME"] == "schedule" and env["CAPTURE_CRON"] in TRIGGERS and
            re.fullmatch("[0-9a-f]{40}", env["GITHUB_SHA"]) and now.utcoffset() is not None,
            "CAPTURE_CONTEXT")
    rid, cron = int(env["GITHUB_RUN_ID"]), env["CAPTURE_CRON"]
    local = now.astimezone(PT)
    date = local.date()
    due = datetime.combine(date, time(7, TRIGGERS[cron]), PT)
    result = dict(day=str(date), run_id=rid, cron=cron, due=due.isoformat(), checked=now.isoformat(),
                  admit=False, action_authority=False)
    if env["GITHUB_RUN_ATTEMPT"] != "1":
        return dict(result, status="RERUN_SUPPRESSED")
    if not in_window(now, date) or local < due:
        return dict(result, status="TIMING_HOLD")
    workflow = get(FLOW)
    require(workflow["path"] == PATH and workflow["state"] == "active" and
            type(workflow["id"]) is int and workflow["id"] > 0, "WORKFLOW_IDENTITY")
    start = datetime.combine(date, time.min, PT)
    def utc(t):
        return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    query = urlencode(dict(branch="main", event="schedule", per_page=100,
                           created=utc(start)+".."+utc(start+timedelta(days=1, seconds=-1))))
    runs = inventory(get(FLOW+"/runs?"+query), "workflow_runs")
    require(1 <= len(runs) <= 4, "RUN_INVENTORY")
    for r in runs:
        require(r["path"] == PATH and r["workflow_id"] == workflow["id"] and
                r["repository"]["full_name"] == REPO and r["repository"]["id"] == REPO_ID and
                r["head_repository"]["id"] == REPO_ID and r["event"] == "schedule" and
                r["head_branch"] == "main" and instant(r["created_at"]).astimezone(PT).date() == date,
                "RUN_IDENTITY")
    current = next((r for r in runs if r["id"] == rid), None)
    require(current and current["head_sha"] == env["GITHUB_SHA"] and
            current["status"] == "in_progress" and current["run_attempt"] == 1, "CURRENT_RUN")
    created = instant(current["created_at"])
    require(due <= created <= instant(current["run_started_at"]) <= now, "TRIGGER_CLOCK")
    owners = [r["id"] for r in runs if r["id"] != rid and already_started(r, get)]
    require(len(owners) <= 1, "MULTIPLE_PRODUCERS")
    result.update(producer=owners[0] if owners else rid, delay_seconds=(created-due).total_seconds(),
                  admit=not owners, status="DUPLICATE_SUPPRESSED" if owners else "PRODUCER")
    return result


if __name__ == "__main__":
    result = decide(github_reader(), os.environ, datetime.now(UTC))
    print(json.dumps(result, sort_keys=True))
    if result["status"] == "TIMING_HOLD":
        print("::warning::Outside the training window. No capture authorized.")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("admit=" + str(result["admit"]).lower(), file=out)
        print("day=" + result["day"], file=out)
