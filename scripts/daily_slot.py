"""Choose one scheduled producer per Pacific date, under workflow-level serialization."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
from time import sleep
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

PRIMARY = "11 8 * * *"
RESERVE = "23 8 * * *"
CRONS = (PRIMARY, RESERVE)
PACIFIC = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc
REPO = "georgemunoz1-ui/sports-model"
WORKFLOW = 433591338


def instant(value):
    at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if at.utcoffset() is None:
        raise ValueError("SLOT_CLOCK")
    return at.astimezone(UTC)


def prior_claim(run, load):
    """A pending workflow can be replaced before GitHub assigns a runner."""
    if run["status"] != "completed":
        # A pending first attempt cannot have crossed the serialized guard.
        if run["status"] in {"queued", "pending", "waiting", "requested"} and run["run_attempt"] == 1:
            return False
        raise ValueError("SLOT_OTHER_RUN_UNSETTLED")
    for attempt in range(1, run["run_attempt"] + 1):
        page = load(run["id"], attempt)
        jobs = page["jobs"]
        if (type(page["total_count"]) is not int or len(jobs) != page["total_count"]
                or len(jobs) >= 100 or len({j["id"] for j in jobs}) != len(jobs)
                or any(j["run_id"] != run["id"] or j["run_attempt"] != attempt
                       or j["head_sha"] != run["head_sha"] or j["status"] != "completed" for j in jobs)):
            raise ValueError("SLOT_JOB_INVENTORY")
        date = [j for j in jobs if j["name"] == "source_date"]
        if not jobs and run["conclusion"] == "cancelled" and attempt == 1:
            continue
        if len(date) != 1:
            raise ValueError("SLOT_DATE_JOB")
        if date[0]["conclusion"] != "skipped":
            return True
        if any(j["name"] != "slot_guard" and j["conclusion"] != "skipped" for j in jobs):
            raise ValueError("SLOT_CONTRADICTORY_JOBS")
    return False


def decide(page, *, rid, attempt, sha, cron, now, load=None):
    """A delayed reserve can arrive first. Never elect by job result or by price coverage."""
    if cron not in CRONS or now.utcoffset() is None:
        raise ValueError("SLOT_TRIGGER")
    day = now.astimezone(PACIFIC).date()
    due = datetime.combine(day, time(8, 11), UTC)
    runs = page["workflow_runs"]
    if (type(page["total_count"]) is not int or not 0 < len(runs) == page["total_count"] < 100
            or len({r["id"] for r in runs}) != len(runs)
            or len({r["run_number"] for r in runs}) != len(runs)):
        raise ValueError("SLOT_INVENTORY_INCOMPLETE")
    for r in runs:
        if (r["event"] != "schedule" or r["head_branch"] != "main"
                or r["path"] != ".github/workflows/daily-card.yml" or r["workflow_id"] != WORKFLOW
                or r["repository"]["full_name"] != REPO or type(r["run_number"]) is not int):
            raise ValueError("SLOT_RUN_IDENTITY")
    current = next((r for r in runs if r["id"] == rid), None)
    if not current or current["head_sha"] != sha or current["run_attempt"] != attempt:
        raise ValueError("SLOT_CURRENT_RUN_MISSING")
    created, started = instant(current["created_at"]), instant(current["run_started_at"])
    trigger_due = due if cron == PRIMARY else due + timedelta(minutes=12)
    if not (trigger_due <= created <= started <= now and created.astimezone(PACIFIC).date() == day):
        raise ValueError("SLOT_ROLLOVER_OR_CLOCK")
    # A later run must never retry an earlier producer that might already have written a
    # partial card. The same run's explicit re-attempt still has its own artifact namespace.
    others = [r for r in runs if r["id"] != rid and due <= instant(r["created_at"]) <= now]
    claims = [r for r in others if prior_claim(r, load)]
    if len(claims) > 1:
        raise ValueError("SLOT_MULTIPLE_PRODUCERS")
    first = claims[0] if claims else current
    admitted = not claims
    return dict(schema="daily.schedule_admission.v1", day=str(day), run_id=rid, attempt=attempt,
                sha=sha, cron=cron, admitted=admitted, producer_run_id=first["id"],
                status="PRODUCER" if admitted else "DUPLICATE_SUPPRESSED",
                nominal_utc=due.isoformat(), trigger_utc=trigger_due.isoformat(),
                created_at=created.isoformat(), started_at=started.isoformat(),
                creation_delay_seconds=(created-due).total_seconds(),
                queue_seconds=(started-created).total_seconds(),
                late=started > due + timedelta(minutes=15), action_authority=False)


def inspect():
    env = os.environ
    if (env["GITHUB_REPOSITORY"] != REPO or env["GITHUB_EVENT_NAME"] != "schedule"
            or env["GITHUB_REF"] != "refs/heads/main"):
        raise ValueError("SLOT_CONTEXT")
    day = datetime.now(PACIFIC).date()
    first = datetime.combine(day, time.min, PACIFIC).astimezone(UTC)
    query = urlencode(dict(branch="main", event="schedule", per_page=100,
                           created=">=" + first.strftime("%Y-%m-%dT%H:%M:%SZ")))
    route = f"repos/{REPO}/actions/workflows/{WORKFLOW}/runs?" + query
    def load(run, attempt):
        path = f"repos/{REPO}/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100"
        return json.loads(subprocess.check_output(["gh", "api", path], timeout=15))

    for delay in (0, 2, 5):
        sleep(delay)
        try:
            page = json.loads(subprocess.check_output(["gh", "api", route], timeout=15))
            return decide(page, rid=int(env["GITHUB_RUN_ID"]), attempt=int(env["GITHUB_RUN_ATTEMPT"]),
                          sha=env["GITHUB_SHA"], cron=env["DAILY_TRIGGER_CRON"], now=datetime.now(UTC), load=load)
        except (subprocess.SubprocessError, ValueError, KeyError, TypeError):
            if delay == 5:
                raise


if __name__ == "__main__":
    try:
        result = inspect()
    except Exception as exc:
        Path("schedule-admission.json").write_text(json.dumps(dict(
            status="ADMISSION_UNVERIFIED", admitted=False, error=type(exc).__name__,
            run_id=os.getenv("GITHUB_RUN_ID"), attempt=os.getenv("GITHUB_RUN_ATTEMPT"),
            sha=os.getenv("GITHUB_SHA"), action_authority=False)))
        raise
    body = json.dumps(result, sort_keys=True)
    print(body)
    Path("schedule-admission.json").write_text(body + "\n")
    with open(os.environ["GITHUB_OUTPUT"], "a") as f:
        print("admit=" + str(result["admitted"]).lower(), file=f)
        print("day=" + result["day"], file=f)
