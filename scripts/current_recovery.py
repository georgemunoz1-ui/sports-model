"""Read the dated recovery dispositions without changing frozen historical registries."""

import hashlib
import json
from pathlib import Path

from harness import recovery_jobs as recovery

ROOT = Path(__file__).resolve().parents[1]
RC = ROOT / "docs/releases/2026-12-05-cbb-rc"
DISPOSITIONS = RC / "recovery-dispositions.json"


def digest(row):
    return hashlib.sha256(
        json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def current_jobs():
    registry = recovery.load(ROOT / recovery.JOBS_PATH)
    record = json.loads(DISPOSITIONS.read_bytes())
    if (
        hashlib.sha256((RC / "result-successor.json").read_bytes()).hexdigest()
        != record["result_sha256"]
    ):
        raise ValueError(
            "Historical migration evidence differs from the approved successor"
        )
    for key, change in record["jobs"].items():
        parent = registry[key]
        if digest(parent) != change["parent_sha256"]:
            raise ValueError(
                "Recovery disposition must be reconciled with changed parent: " + key
            )
        row, error = recovery.advance(
            parent,
            now_utc=record["decided_at_utc"],
            status=change["status"],
            units_done=change["units_done"],
            disposition=change.get("disposition"),
            note=change["reason"],
        )
        if error:
            raise ValueError(error)
        if "phases" in change:
            row["phases"] = {**parent["phases"], **change["phases"]}
        if "quarantine" in change:
            row["quarantine"] = change["quarantine"]
        registry[key] = row
    return registry
