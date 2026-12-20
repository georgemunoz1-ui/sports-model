"""Read-only triage preflight. Never extends reviews or authorizes a release."""
import argparse
import datetime as dt
import json
from pathlib import Path
if __package__:
    from . import standing_health_triage as triage
else:
    import standing_health_triage as triage


def inspect_reviews(register, sessions, now, hours=48, root=triage.ROOT):
    if hours < 1 or hours > 168:
        raise ValueError("hours must be in 1..168")
    report = triage.report(register, sessions, now, root=root)
    cutoff = now + dt.timedelta(hours=hours)
    upcoming = []
    for issue in register["issues"]:
        if issue["status"] in ("RESOLVED", "DESCOPED"):
            continue
        changed = issue.get("last_material_change_at_utc")
        if not changed:
            continue
        onset = triage.stamp(changed) + dt.timedelta(days=14)
        next_at = issue.get("escalation", {}).get("next_action_at_utc")
        due = max(onset, triage.stamp(next_at)) if next_at else onset
        if due <= cutoff:
            upcoming.append({"issue_id": issue["issue_id"], "owner": issue["owner"],
                             "review_boundary_utc": due.isoformat(),
                             "next_action": issue["next_action"]})
    return {"checked_at": now.isoformat(), "hours": hours, "upcoming": upcoming,
            "validation_errors": report["validation_errors"],
            "action_authority": False, "official_release_eligible": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=int, default=48)
    args = parser.parse_args()
    result = inspect_reviews(json.loads((triage.ROOT / triage.REGISTER).read_text()),
                             triage.read_sessions(triage.ROOT / triage.LEDGER),
                             dt.datetime.now(dt.timezone.utc), args.hours)
    print(json.dumps(result, indent=2))
    raise SystemExit(1 if result["validation_errors"] else 2 if result["upcoming"] else 0)
