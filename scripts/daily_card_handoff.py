"""Independently verify the consolidated GitHub artifact from one native run attempt."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import PurePosixPath
import re
import zlib
from zipfile import BadZipFile, ZipFile

from scripts.daily_card_workflow import EMPTY_FBS_STATUS, EMPTY_PROVIDER, LEAGUES

MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_EXPANDED_BYTES = 256 * 1024 * 1024
MAX_MEMBERS = 512


class HandoffError(ValueError):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


def require(valid, reason):
    if not valid:
        raise HandoffError("ARTIFACT_INVALID", reason)


def read_payload(archive_bytes):
    """Hash every manifest member; never extract the archive onto the filesystem."""
    with ZipFile(io.BytesIO(archive_bytes)) as archive:
        members = archive.infolist()
        require(len(members) <= MAX_MEMBERS, "too many ZIP members")
        require(sum(m.file_size for m in members) <= MAX_EXPANDED_BYTES, "expanded ZIP exceeds limit")
        files = {}
        for member in members:
            if member.is_dir():
                continue
            name = member.filename
            path = PurePosixPath(name)
            require(not path.is_absolute() and ".." not in path.parts and str(path) == name
                    and "\\" not in name and name not in files, "invalid or duplicate ZIP member")
            files[name] = member
        manifest = json.loads(archive.read(files["manifest.json"]))
        require(isinstance(manifest, dict) and set(manifest) == set(files) - {"manifest.json"},
                "aggregate manifest file census mismatch")
        for name, expected in manifest.items():
            with archive.open(files[name]) as stream:
                require(hashlib.file_digest(stream, "sha256").hexdigest() == expected,
                        f"aggregate manifest digest mismatch: {name}")
        report = json.loads(archive.read(files["report.json"]))
        board = json.loads(archive.read(files["board.json"]))
    return report, board, manifest


def inspect_report(report, board, manifest, day, run_id, attempt):
    require(report["schema"] == "sports.daily_card_aggregate.v1" and report["date"] == day,
            "wrong aggregate schema or slate")
    require(report["action_authority"] is False, "unexpected aggregate authority")
    require(isinstance(board, list) and type(report["board_rows"]) is int
            and len(board) == report["board_rows"], "board count mismatch")
    status = report["status"]
    require(status in {"NATIVE_EVIDENCE_AVAILABLE_FULL_SLATE_NOT_CERTIFIED", "PARTIAL_OR_BLOCKED"},
            "unknown aggregate disposition")
    stages = report["stage_results"]
    require(isinstance(stages, dict) and set(stages) == {"raw-operational", "raw-recovery", *LEAGUES},
            "aggregate stage census mismatch")
    verified = set()
    for label, stage in stages.items():
        expected = f"evidence-{label}-{day}-{run_id}-{attempt}"
        require(stage["artifact"] == expected, "stage references another run, attempt or slate")
        if stage.get("status") != "MISSING_OR_INVALID_ARTIFACT" or any(
                key in stage for key in ("date", "run_id", "run_attempt")):
            require(stage["date"] == day and str(stage["run_id"]) == str(run_id)
                    and str(stage["run_attempt"]) == str(attempt), "incorrect stage receipt identity")
        if "stage" in stage:
            require(stage["stage"] == label, "incorrect stage label")
        if stage.get("card"):
            card = f"native/{label}/{PurePosixPath(stage['card']).name}"
            require(card in manifest and stage["card_sha256"] == manifest[card], "native card digest mismatch")
            verified.update((label, event_id) for event_id in stage["verified_event_ids"])
    seen = set()
    counted = set()
    for row in board:
        key = (row["league"], row["event_id"])
        require(isinstance(key[1], str) and key[1] and key not in seen and key[0] in stages,
                "duplicate or unbound board fixture")
        seen.add(key)
        require(type(row["verified_pregame"]) is bool, "invalid pregame status")
        if row["verified_pregame"]:
            counted.add(key)
    require(verified == counted, "verified forecast IDs disagree with stage receipts")
    accepted = {"ACQUIRED", "VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE",
                EMPTY_PROVIDER, EMPTY_FBS_STATUS}
    failed_stages = {label for label, stage in stages.items() if stage["status"] not in accepted}
    failed_jobs = {label for label, result in report["job_results"].items() if result != "success"}
    require(set(report["failed_stages"]) == failed_stages and set(report["failed_jobs"]) == failed_jobs,
            "aggregate failure counts disagree with stage or job evidence")
    failures = bool(failed_stages or failed_jobs)
    require(not failures or status == "PARTIAL_OR_BLOCKED", "aggregate disposition hides failed jobs or stages")
    if not counted:
        return "EMPTY", 0
    if status == "PARTIAL_OR_BLOCKED" or len(counted) < len(board):
        return "PARTIAL", len(counted)
    return "COVERAGE_RECORDED", len(counted)


def verify_handoff(*, slate_date, run_id, run_attempt, artifacts, download):
    """Use GitHub run-scoped artifact-list rows and an authenticated download by ID.

    The caller owns repository/workflow/default-branch verification, listing pagination
    and network timeouts. ZIP, aggregate and stage identities are verified here.
    """
    name = f"daily-card-{slate_date}-{run_id}-{run_attempt}"
    matches = [item for item in artifacts if item.get("name") == name]
    if not matches:
        raise HandoffError("ARTIFACT_MISSING", f"exact attempt artifact absent: {name}")
    require(len(matches) == 1, "multiple artifacts match the exact run identity")
    artifact = matches[0]
    artifact_id = artifact.get("id")
    require(type(artifact_id) is int and artifact_id > 0 and artifact.get("expired") is False,
            "invalid or expired GitHub artifact")
    require((artifact.get("workflow_run") or {}).get("id") == run_id, "artifact belongs to another run")
    require(type(artifact.get("size_in_bytes")) is int and 0 < artifact["size_in_bytes"] <= MAX_ARCHIVE_BYTES,
            "invalid GitHub ZIP size")
    digest = artifact.get("digest")
    require(isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest), "missing GitHub ZIP digest")
    data = download(artifact_id)
    require(isinstance(data, bytes) and 0 < len(data) <= MAX_ARCHIVE_BYTES, "invalid downloaded ZIP size")
    sha = hashlib.sha256(data).hexdigest()
    require(digest == "sha256:" + sha, "downloaded ZIP does not match GitHub digest")
    try:
        report, board, manifest = read_payload(data)
        status, count = inspect_report(report, board, manifest, slate_date, run_id, run_attempt)
    except HandoffError:
        raise
    except (BadZipFile, KeyError, TypeError, AttributeError, RuntimeError, ValueError, OSError, EOFError, zlib.error) as exc:
        raise HandoffError("ARTIFACT_INVALID", f"invalid consolidated artifact: {exc}") from exc
    return {
        "status": status, "slate_date": slate_date, "run_id": run_id, "run_attempt": run_attempt,
        "artifact_id": artifact_id, "artifact_name": name, "sha256": sha, "aggregate_status": report["status"],
        "board_rows": len(board), "verified_forecast_rows": count,
        "failed_stages": report["failed_stages"], "failed_jobs": report["failed_jobs"],
    }
