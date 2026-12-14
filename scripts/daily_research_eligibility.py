"""Admit native research stages for the two recorded overdue recovery jobs only."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

FAILURE = "recovery jobs (9 registered, 2 overdue, 4 defect(s) still owned)"
OVERDUE = {
    "! OVERDUE RJ-005-WNBA-FEATURE-PIPELINE 11/17 due 2026-09-16T17:00:00Z",
    "! OVERDUE RJ-006-NFL-MODEL-RESTORATION 1/6 due 2026-09-09T00:00:00Z",
}
ENFORCEMENT = "Enforce retained repository health as the final checks verdict"
REQUIRED_STEPS = {
    "Record complete repository health independently",
    "Retain complete health transcript and actual exit code",
    "Offline contracts and native CLI smoke tests",
    "Exercise interrupted inference against the pinned NFL runtime",
    "Lint workflow",
    "Verify native CBB capture and immutable replay contracts",
    "Verify the effective CBB identity matcher on the pinned checkout",
    "Verify downloaded fixture and nested native manifest",
}
# These steps are conditional on a changed PR path or a successful cache save.
OPTIONAL_STEPS = {
    "Check applicability of the public CBB history source test",
    "Capture and verify public CBB history and source receipts",
    "Retain CBB source-only evidence",
    "Post Run actions/setup-python@v5",
}


def verify_checks(jobs, run_id, attempt, sha):
    if jobs["total_count"] != len(jobs["jobs"]):
        raise ValueError("Incomplete attempt job inventory")
    job, = [job for job in jobs["jobs"] if job["name"] == "checks"]
    if (str(job["run_id"]), str(job["run_attempt"]), job["head_sha"], job["status"],
            job["conclusion"]) != (run_id, attempt, sha, "completed", "failure"):
        raise ValueError("Checks job identity or outcome mismatch")
    outcomes = {s["name"]: s["conclusion"] for s in job["steps"]}
    if any(outcomes.get(name) != "success" for name in REQUIRED_STEPS) or outcomes.get(ENFORCEMENT) != "failure":
        raise ValueError("Missing completed offline checks or final health refusal")
    for step in job["steps"]:
        name, result = step["name"], step["conclusion"]
        if step["status"] != "completed" or not (
                result == "success" or (name == ENFORCEMENT and result == "failure")
                or (name in OPTIONAL_STEPS and result == "skipped")):
            raise ValueError(f"Unexpected checks step outcome: {name}: {result}")


def verify_health(receipt, transcript, run_id, attempt, sha):
    if (not re.fullmatch(r"[0-9a-f]{40}", sha)
            or (receipt["run_id"], receipt["run_attempt"], receipt["checked_out_sha"]) != (run_id, attempt, sha)
            or type(receipt["exit_code"]) is not int or receipt["exit_code"] != 1
            or receipt["release_clearance"] is not False or receipt["action_authority"] is not False):
        raise ValueError("Health receipt identity, exit code or authority mismatch")
    lines = transcript.splitlines()
    failures = [line for line in lines if line.startswith("[FAIL]")]
    label = f"[FAIL] {FAILURE}"
    warnings = sum(line.startswith("[WARN]") for line in lines)
    if (failures != [label]
            or [line for line in lines if line.startswith("REPOSITORY_HEALTH_")]
            != [f"REPOSITORY_HEALTH_RED — 1 fail, {warnings} warn"]
            or lines[-1:] != [f"Fix FAILs before new work: {[FAILURE]}"]):
        raise ValueError("Health evidence does not establish the sole recorded recovery failure")
    # The reporter emits integrity errors and overdue job details together directly
    # below the failed check. An integrity error must never share this exception.
    detail = []
    for line in lines[lines.index(label) + 1:]:
        if not line.startswith(" "):
            break
        detail.append(line.strip())
    if len(detail) != len(OVERDUE) or set(detail) != OVERDUE:
        raise ValueError("Recovery details differ from the two known overdue jobs")
    readiness = [line for line in lines if line.startswith("CURRENT_DATA_READINESS:")]
    if readiness not in (["CURRENT_DATA_READINESS: CURRENT"], ["CURRENT_DATA_READINESS: STALE_SNAPSHOT"]):
        raise ValueError("Missing or unknown readiness evidence")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()
    verify_checks(json.loads(args.jobs.read_bytes()), args.run_id, args.attempt, args.sha)
    with args.archive.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != args.digest:
            raise ValueError("Health archive digest mismatch")
        with ZipFile(f) as archive:
            if sorted(archive.namelist()) != ["healthcheck.txt", "receipt.json"]:
                raise ValueError("Unexpected health artifact members")
            verify_health(json.loads(archive.read("receipt.json")), archive.read("healthcheck.txt").decode(),
                          args.run_id, args.attempt, args.sha)
    print("Native research evidence eligible. Repository health remains RED.")


if __name__ == "__main__":
    main()
