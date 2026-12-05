"""Reconcile the current Pacific slate with the default-branch native daily card."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
from urllib import error, parse, request
import uuid
from zoneinfo import ZoneInfo

from scripts.daily_card_claim import GitHub, REPOSITORY, acquire_tag, read_owner, read_tag_with_clock
from scripts.daily_card_handoff import HandoffError, MAX_ARCHIVE_BYTES, verify_handoff

PACIFIC = ZoneInfo("America/Los_Angeles")
UTC = dt.timezone.utc
WORKFLOW = "/actions/workflows/daily-card.yml"
IN_PROGRESS = {"requested", "queued", "pending", "in_progress", "waiting"}
VISIBILITY_INTERVAL = dt.timedelta(minutes=30)
REGRESSION_DOWNLOAD = "Download regression fixture"


def pages(api, path, key, **filters):
    """Never infer absence from an incomplete Actions search."""
    rows = []
    page = 1
    while True:
        query = parse.urlencode({**filters, "page": page, "per_page": 100})
        data = api.request("GET", f"{path}?{query}")
        batch = data[key]
        total = data["total_count"]
        if not isinstance(batch, list) or type(total) is not int or total < 0:
            raise ValueError("INVALID_ACTIONS_SEARCH")
        rows.extend(batch)
        if len(batch) < 100 or len(rows) >= total:
            if len(rows) != total or len({r["id"] for r in rows}) != total:
                raise ValueError("INCOMPLETE_ACTIONS_SEARCH")
            return rows
        if page >= 10:
            raise ValueError("ACTION_SEARCH_LIMIT")
        page += 1


def in_scope(run, workflow_id, day):
    if (run["workflow_id"] != workflow_id or run["head_branch"] != "main"
            or run["event"] not in ("schedule", "workflow_dispatch")
            or run["repository"]["full_name"] != REPOSITORY
            or run["head_repository"]["full_name"] != REPOSITORY):
        return False
    created = dt.datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
    return created.astimezone(PACIFIC).date() == day


def download_artifact(api, artifact_id, token):
    """Send credentials only to the API. Read the signed HTTPS archive anonymously."""
    if type(artifact_id) is not int or artifact_id <= 0:
        raise ValueError("INVALID_ARTIFACT_ID")
    class SignedRedirect(request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if parse.urlsplit(newurl).scheme != "https":
                raise ValueError("INSECURE_ARTIFACT_REDIRECT")
            return request.Request(newurl, headers={"User-Agent": "daily-card-handoff"})
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "daily-card-handoff"}
    if token:
        headers["Authorization"] = "Bearer " + token
    url = f"https://api.github.com/repos/{api.repository}/actions/artifacts/{artifact_id}/zip"
    with request.build_opener(SignedRedirect).open(request.Request(url, headers=headers), timeout=45) as response:
        archive = response.read(MAX_ARCHIVE_BYTES + 1)
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise ValueError("ARTIFACT_TOO_LARGE")
    return archive


def pre_producer_download_failure(api, run):
    """Full-run retry is safe only when checks failed and no producer started."""
    if run["run_attempt"] != 1 or run["conclusion"] != "failure":
        return False
    jobs = pages(api, f"/actions/runs/{run['id']}/attempts/1/jobs", "jobs")
    checks = [j for j in jobs if j["name"] == "checks"]
    other = [j for j in jobs if j["name"] != "checks"]
    return (len(checks) == 1 and checks[0]["conclusion"] == "failure" and bool(other)
            and all(j["conclusion"] == "skipped" for j in other)
            and [s["name"] for s in checks[0]["steps"] if s["conclusion"] == "failure"]
            == [REGRESSION_DOWNLOAD])


def perform_recovery(api, day, now, revision, run, observe_only):
    retry = run is not None
    action = "RETRY_PREPRODUCER_FAILURE" if retry else "DISPATCH_MISSING_RUN"
    base = "daily-card-recovery-retry" if retry else "daily-card-recovery-dispatch"
    expected = {"schema": "sports.daily_card_recovery_intent.v1", "date": str(day),
                "repository": api.repository, "action": action, "run_id": str(run["id"]) if retry else None}
    # Each pass has just re-read the owner, run inventory, and (for retries) artifact
    # and job evidence. A stale date or new attempt cannot authorize another POST.
    for sequence in (1, 2):
        name = f"{base}/{day}" if sequence == 1 else f"{base}-2/{day}"
        existing = read_tag_with_clock(api, name)
        if existing is None:
            break
        record, server_clock = existing
        if not all(record.get(k) == v for k, v in {**expected, "sequence": sequence}.items()):
            raise ValueError("INVALID_RECOVERY_INTENT")
        if not isinstance(server_clock, str):
            raise ValueError("INVALID_RECOVERY_INTENT_CLOCK")
        created = dt.datetime.fromisoformat(server_clock.replace("Z", "+00:00"))
        if created.tzinfo is None or created.astimezone(PACIFIC).date() != day:
            raise ValueError("INVALID_RECOVERY_INTENT_CLOCK")
        if now < created + VISIBILITY_INTERVAL:
            return {"status": "PRIOR_REQUEST_AWAITS_RECONCILIATION", "action": action,
                    "intent_ref": name, "sequence": sequence,
                    "recheck_after_utc": (created + VISIBILITY_INTERVAL).isoformat(), "write_performed": False}
    else:
        return {"status": "RECOVERY_REQUESTS_EXHAUSTED", "action": action, "sequence": 2,
                "intent_ref": name, "write_performed": False}
    if observe_only:
        return {"status": "RECOVERY_AVAILABLE", "action": action, "sequence": sequence, "write_performed": False}
    intent = {**expected, "head_sha": revision, "sequence": sequence, "nonce": str(uuid.uuid4())}
    winner = acquire_tag(api, name, revision, intent)
    if winner != intent:
        if not all(winner.get(k) == v for k, v in {**expected, "sequence": sequence}.items()):
            raise ValueError("INVALID_RECOVERY_INTENT")
        return {"status": "PRIOR_REQUEST_AWAITS_RECONCILIATION", "action": action,
                "intent_ref": name, "sequence": sequence, "write_performed": False}
    try:
        if retry:
            api.request("POST", f"/actions/runs/{run['id']}/rerun", {})
            result = {"status": "RETRY_REQUESTED", "run_id": run["id"]}
        else:
            response = api.request("POST", WORKFLOW + "/dispatches",
                                   {"ref": "main", "inputs": {"date": str(day)}})
            requested = (response or {}).get("workflow_run_id")
            if type(requested) is not int or requested <= 0:
                raise ValueError("DISPATCH_RETURNED_NO_RUN_ID")
            result = {"status": "DISPATCH_REQUESTED", "run_id": requested}
    except error.HTTPError as exc:
        status = "REQUEST_REJECTED" if 400 <= exc.code < 500 and exc.code != 408 else "REQUEST_UNCONFIRMED"
        result = {"status": status, "reason": safe_reason(exc)}
    except (error.URLError, OSError, ValueError) as exc:
        # GitHub may have accepted a POST before its response was lost. The dated
        # intent survives. Observe the server on the next pass; never resend blind.
        result = {"status": "REQUEST_UNCONFIRMED", "reason": safe_reason(exc)}
    return {**result, "intent_ref": name, "action": action, "sequence": sequence, "request_attempted": True}


def reconcile(api, day, now, observe_only, download):
    today = now.astimezone(PACIFIC).date()
    if day > today or (day < today and not observe_only):
        raise ValueError("ONLY_CURRENT_PACIFIC_SLATE")
    meta = api.request("GET", WORKFLOW)
    if meta["path"] != ".github/workflows/daily-card.yml":
        raise ValueError("WRONG_WORKFLOW")
    owner = read_owner(api, str(day))
    run = None
    if owner:
        run = api.request("GET", f"/actions/runs/{int(owner['run_id'])}")
        if not (in_scope(run, meta["id"], day) and str(run["id"]) == owner["run_id"]
                and run["head_sha"] == owner["head_sha"]):
            raise ValueError("OWNER_RUN_MISMATCH")
    else:
        start = dt.datetime.combine(day, dt.time(), PACIFIC).astimezone(UTC)
        stop = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), PACIFIC).astimezone(UTC)
        interval = f"{start:%Y-%m-%dT%H:%M:%SZ}..{stop-dt.timedelta(seconds=1):%Y-%m-%dT%H:%M:%SZ}"
        matching, ambiguous = [], []
        for event in ("schedule", "workflow_dispatch"):
            candidates = pages(api, WORKFLOW + "/runs", "workflow_runs",
                               event=event, branch="main", created=interval)
            for candidate in candidates:
                if not in_scope(candidate, meta["id"], day):
                    continue
                title = candidate["display_title"]
                if candidate["event"] == "schedule" or title == f"Daily card {day}":
                    matching.append(candidate)
                elif not title.startswith("Daily card "):
                    ambiguous.append(candidate["id"])
        if ambiguous or len(matching) > 1:
            return {"status": "NATIVE_RUN_IDENTITY_PENDING",
                    "candidate_ids": sorted(ambiguous + [r["id"] for r in matching])}
        if matching:
            run = matching[0]

    if not run:
        if day < today:
            return {"status": "HISTORICAL_NATIVE_RUN_ABSENT", "write_performed": False}
        if meta["state"] != "active":
            return {"status": "WORKFLOW_DISABLED"}
        # Native cron is 12:17 UTC. Permit 30 minutes for a delayed trigger.
        if now < dt.datetime.combine(day, dt.time(12, 47), UTC):
            return {"status": "AWAITING_PRIMARY_SCHEDULE"}
        revision = None if observe_only else api.request("GET", "/git/ref/heads/main")["object"]["sha"]
        return perform_recovery(api, day, now, revision, None, observe_only)

    run_info = {"run_id": run["id"], "run_attempt": run["run_attempt"], "head_sha": run["head_sha"],
                "native_event": run["event"], "native_status": run["status"],
                "native_conclusion": run.get("conclusion"), "owner_verified": bool(owner)}
    if run["status"] in IN_PROGRESS:
        return {**run_info, "status": "FOLLOWING_NATIVE_RUN"}
    if run["status"] != "completed":
        return {**run_info, "status": "UNKNOWN_NATIVE_STATUS"}
    artifacts = pages(api, f"/actions/runs/{run['id']}/artifacts", "artifacts")
    try:
        readback = verify_handoff(slate_date=str(day), run_id=run["id"], run_attempt=run["run_attempt"],
                                  artifacts=artifacts, download=download)
        return {**run_info, **readback}
    except HandoffError as exc:
        if (day == today and exc.code == "ARTIFACT_MISSING" and meta["state"] == "active"
                and pre_producer_download_failure(api, run)):
            return {**run_info, **perform_recovery(api, day, now, run["head_sha"], run, observe_only)}
        return {**run_info, "status": exc.code, "reason": str(exc)}


def safe_reason(exc):
    # Transport errors can carry a signed redirect URL. Report the class or HTTP code.
    if isinstance(exc, error.HTTPError):
        return f"HTTP_{exc.code}"
    return str(exc) if isinstance(exc, ValueError) and str(exc).isupper() else type(exc).__name__


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="Pacific slate, YYYY-MM-DD. Earlier days require --observe-only. Defaults to today.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--observe-only", dest="recover", action="store_false", help="Read only (default).")
    mode.add_argument("--recover", action="store_true", help="Explicitly authorize bounded same-day requests.")
    parser.set_defaults(recover=False)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    now = dt.datetime.now(UTC)
    receipt = {"schema": "sports.daily_card_recovery.v1", "observed_utc": now.isoformat(),
               "repository": REPOSITORY, "observe_only": not args.recover, "action_authority": False}
    try:
        day = dt.date.fromisoformat(args.date) if args.date else now.astimezone(PACIFIC).date()
        receipt["slate_date"] = day.isoformat()
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if args.recover and not token:
            raise ValueError("RECOVERY_CREDENTIAL_REQUIRED")
        api = GitHub(token)
        receipt.update(reconcile(api, day, now, not args.recover, lambda i: download_artifact(api, i, token)))
    except Exception as exc:
        receipt.update(status="RECONCILIATION_ERROR", reason=safe_reason(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))
    return 0 if receipt["status"] in {
        "AWAITING_PRIMARY_SCHEDULE", "FOLLOWING_NATIVE_RUN", "DISPATCH_REQUESTED", "RETRY_REQUESTED",
        "COVERAGE_RECORDED", "RECOVERY_AVAILABLE",
    } else 1


if __name__ == "__main__":
    raise SystemExit(main())
