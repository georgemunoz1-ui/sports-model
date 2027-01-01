"""Read-only explanatory sidecar. No downstream job uses this for admission."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path

from scripts import current_recovery, daily_research_eligibility, rj006_recovery


def report(receipt, transcript, *, run_id, attempt, sha):
    if (receipt["run_id"], receipt["run_attempt"], receipt["checked_out_sha"]) != (run_id,attempt,sha):
        raise ValueError("Health transcript belongs to another checkout or attempt")
    stamp = datetime.fromisoformat(receipt["observed_at_utc"])
    if stamp.utcoffset() is None:
        raise ValueError("Missing clock zone")
    jobs = current_recovery.current_jobs(as_of=stamp)
    status = current_recovery.recovery.status_report(
        jobs, stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    overdue = [j for j in status["jobs"] if j["overdue"]]
    lines = transcript.splitlines()
    observed = sorted(s.strip() for s in lines if s.strip().startswith("! OVERDUE "))
    expected = sorted("! OVERDUE {job_id} {progress} due {deadline_utc}".format(**j) for j in overdue)
    try:
        daily_research_eligibility.verify_health(receipt, transcript, run_id, attempt, sha)
        rejection = None
    except ValueError as exc:
        rejection = str(exc)
    register = json.loads((current_recovery.ROOT/"docs/releases/official_release_blocker_register.json").read_bytes())
    reviews = []
    for issue in register["issues"]:
        if issue.get("release_blocking") and issue.get("escalation"):
            due = datetime.fromisoformat(issue["escalation"]["next_action_at_utc"].replace("Z","+00:00"))
            if (due-stamp).total_seconds() <= 48*3600:
                reviews.append(dict(id=issue["issue_id"], due_utc=due.isoformat(),
                                    overdue=due<=stamp, owner=issue["owner"]))
    return dict(schema="sports.daily_health_readback.v1", receipt=receipt,
                transcript_sha256=sha256(transcript.encode()).hexdigest(),
                failures=[s for s in lines if s.startswith("[FAIL]")],
                warnings=[s for s in lines if s.startswith("[WARN]")],
                triage_errors=[s.strip() for s in lines if s.strip().startswith("TRIAGE_ERROR:")],
                overdue=overdue, recovery_integrity_errors=status["integrity_problems"],
                overdue_transcript_matches=observed==expected, review_due_within_48h=reviews,
                research_exception_transcript_rejection=rejection,
                wnba=jobs["RJ-005-WNBA-FEATURE-PIPELINE"]["historical_readback"],
                nfl=jobs[rj006_recovery.JOB]["verified_recovery"],
                nfl_remaining=jobs[rj006_recovery.JOB]["remaining_components"],
                registration_authority=False, release_clearance=False, action_authority=False, official_units=0)


if __name__ == "__main__":
    root = Path("health-evidence")
    result = report(json.loads((root/"receipt.json").read_bytes()),
                    (root/"healthcheck.txt").read_bytes().decode(),
                    run_id=os.environ["GITHUB_RUN_ID"], attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                    sha=os.environ["GITHUB_SHA"])
    payload = json.dumps(result, sort_keys=True, indent=2, allow_nan=False)
    Path("daily-health-readback.json").write_text(payload+"\n")
    print(payload)
    if not result["overdue_transcript_matches"] or result["recovery_integrity_errors"]:
        raise SystemExit("Recovery transcript differs from verified registry")
