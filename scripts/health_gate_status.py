"""Fail-closed CI adjudicator for the *recorded* repository health verdict.

This does not repair health or grant release authority. Evidence is retained before
this gate runs; a failed healthcheck cannot be masked by continue-on-error.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

SUMMARY = re.compile(r"^REPOSITORY_HEALTH_(GREEN|RED) — ([0-9]+) fail, ([0-9]+) warn$", re.M)


def enforce(log: str, exit_code: int, *, checked_out_sha=None, expected_sha=None) -> None:
    # Step 7 and the final verdict share a transcript. Report every independent
    # condition on the first attempt, even when the subprocess already failed.
    blockers = []
    if type(exit_code) is not int or exit_code != 0:
        blockers.append("HEALTH_EXIT_NONZERO")
    if expected_sha is not None:
        if not isinstance(checked_out_sha, str) or checked_out_sha != expected_sha or not re.fullmatch(r"[0-9a-f]{40}", expected_sha):
            blockers.append("HEALTH_CHECKOUT_MISMATCH")
    status = SUMMARY.findall(log)
    if len(status) != 1 or status[0] != ("GREEN", "0", "0"):
        blockers.append("HEALTH_SUMMARY_NOT_FULLY_GREEN")
    readiness = re.findall(r"^CURRENT_DATA_READINESS: (.*)$", log, re.M)
    if readiness != ["CURRENT"]:
        blockers.append("HEALTH_DATA_READINESS_UNVERIFIED_OR_STALE")
    if blockers:
        raise ValueError(", ".join(blockers))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--receipt", type=Path)
    mode.add_argument("--exit-code-file", type=Path)
    p.add_argument("--log", type=Path, required=True)
    p.add_argument("--expected-sha")
    a = p.parse_args(argv)
    try:
        if a.receipt:
            receipt = json.loads(a.receipt.read_text())
            exit_code = receipt["exit_code"]
            checkout = receipt.get("checked_out_sha")
        else:
            exit_code = int(a.exit_code_file.read_text().strip())
            checkout = None
        log = a.log.read_text()
        for line in log.splitlines():
            if line.startswith(("[FAIL]", "[WARN]", "REPOSITORY_HEALTH_", "CURRENT_DATA_SNAPSHOT:",
                                "CURRENT_DATA_READINESS:")):
                print("Retained health |", line, flush=True)
        enforce(log, exit_code, checked_out_sha=checkout, expected_sha=a.expected_sha)
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        print(f"REPOSITORY_HEALTH_GATE_REFUSED: {type(exc).__name__}:{exc}", file=sys.stderr)
        return 1
    print("REPOSITORY_HEALTH_GATE_PASS: 0 failures, 0 warnings; current/readable status")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
