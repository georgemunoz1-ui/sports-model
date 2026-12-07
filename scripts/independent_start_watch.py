"""Read-only daily producer observer for a scheduler outside GitHub Actions."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.forecast_control_audit import PACIFIC, instant, runs_between, slot, watch


def read_census(path, trusted_sha, day, as_of):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != trusted_sha:
        raise ValueError("INDEPENDENT_CENSUS_HASH_MISMATCH")
    doc = json.loads(raw)
    if doc["date"] != day.isoformat() or not doc["scopes"] or not doc["source_url"] or instant(doc["retrieved_at"]) > as_of:
        raise ValueError("INDEPENDENT_CENSUS_SCOPE_OR_CLOCK")
    events = {}
    for row in doc["fixtures"]:
        start = instant(row["start_utc"])
        if (start.astimezone(PACIFIC).date() != day or type(row["eligible"]) is not bool or not row["phase"]
                or row["event_id"] in events or not row["home"] or not row["away"] or row["home"] == row["away"]):
            raise ValueError("INDEPENDENT_CENSUS_IDENTITY")
        events[row["event_id"]] = (row["home"], row["away"], start, row["phase"], row["eligible"])
    return doc, events


def observe(day, as_of, official, native, read_runs=runs_between):
    issues = []
    events = {}
    recorded = {}
    mismatches = None
    sources = {}
    try:
        off, events = read_census(*official, day, as_of)
        sources["official"] = {"url": off["source_url"], "sha256": official[1], "retrieved_at": off["retrieved_at"]}
        nat, recorded = read_census(*native, day, as_of)
        if set(nat["scopes"]) != set(off["scopes"]) or nat["source_url"] == off["source_url"]:
            raise ValueError("INDEPENDENT_CENSUS_SOURCES_OR_SCOPE")
        sources["native"] = {"url": nat["source_url"], "sha256": native[1], "retrieved_at": nat["retrieved_at"]}
        mismatches = sorted(k for k in events.keys() | recorded.keys() if events.get(k) != recorded.get(k))
        if mismatches:
            issues.append("SCHEDULE_DISAGREEMENT")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        issues.append("SCHEDULE_EVIDENCE_UNVERIFIED")
    earliest = min((parts[2] for feed in (events, recorded) for parts in feed.values() if parts[4]), default=None)
    if earliest and any(instant(source["retrieved_at"]) >= earliest for source in sources.values()):
        issues.append("CENSUS_CAPTURE_AFTER_START_OR_AT_START")
    deadline = slot(day) + timedelta(minutes=15)
    if earliest:
        deadline = min(deadline, earliest - timedelta(minutes=15))
    try:
        runs = read_runs(day, day + timedelta(days=1))
        evidence = watch(day, as_of, runs, 15)
        actual = instant(evidence["actual_start"]) if evidence["actual_start"] else None
        if actual and actual > deadline:
            issues.append("LATE_PRODUCER_START")
        elif actual is None and as_of >= deadline:
            issues.append("MISSING_PRODUCER_START")
    except Exception as exc:
        evidence = {"status": "PRODUCER_STATUS_UNAVAILABLE", "error_type": type(exc).__name__}
        issues.append("PRODUCER_STATUS_UNAVAILABLE")
    return {"date": day.isoformat(), "observed_at": as_of.isoformat(), "issues": issues, "sources": sources,
            "mismatched_or_missing_event_ids": mismatches, "first_eligible_start": earliest.isoformat() if earliest else None,
            "deadline": deadline.isoformat(), "producer": evidence, "action_authority": False}


def deliver(alert, receiver):
    address = urlsplit(receiver)
    if address.scheme != "https" and not (address.scheme == "http" and address.hostname in {"localhost", "127.0.0.1", "::1"}):
        raise ValueError("ALERT_RECEIVER_REQUIRES_HTTPS")
    key = hashlib.sha256(json.dumps([alert["date"], sorted(alert["issues"]), alert["mismatched_or_missing_event_ids"]],
                                    separators=(",", ":")).encode()).hexdigest()
    body = json.dumps({"alert_key": key, "observation": alert}, sort_keys=True).encode()
    request = Request(receiver, data=body, headers={"Content-Type": "application/json", "Idempotency-Key": key})
    with urlopen(request, timeout=10) as response:
        acknowledgement = json.loads(response.read(8192))
    if acknowledgement.get("alert_key") != key or not acknowledgement.get("delivery_id"):
        raise ValueError("ALERT_DELIVERY_UNVERIFIED")
    acknowledged = datetime.now(timezone.utc)
    first_start = alert["first_eligible_start"]
    return {"alert_key": key, "delivery_id": acknowledgement["delivery_id"],
            "acknowledged_at": acknowledged.isoformat(),
            "acknowledged_before_first_eligible_start": acknowledged < instant(first_start) if first_start else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for role in ("official", "native"):
        parser.add_argument("--" + role + "-census", required=True, type=Path)
        parser.add_argument("--" + role + "-sha256", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    at = datetime.now(timezone.utc)
    result = observe(at.astimezone(PACIFIC).date(), at, (args.official_census, args.official_sha256),
                     (args.native_census, args.native_sha256))
    try:
        if result["issues"]:
            result["delivery"] = deliver(result, os.environ["FORECAST_WATCH_RECEIVER"])
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x") as out:
            json.dump(result, out, sort_keys=True, indent=2)
    if result["issues"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
