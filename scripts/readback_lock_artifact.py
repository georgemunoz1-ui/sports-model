"""Verify the uploaded daily workflow lock fixture with bounded transport retries."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time
from zipfile import ZipFile

from scripts import daily_card_workflow as daily


def api(endpoint):
    return subprocess.run(["gh", "api", endpoint], check=True, capture_output=True, timeout=45).stdout


def verify_archive(path, digest, original):
    if daily.digest(path) != digest:
        raise ValueError("LOCK_ARCHIVE_SHA256_MISMATCH")

    # Only paths in the trusted pre-upload fixture may be materialized.
    expected = sorted(p.relative_to(original).as_posix() for p in original.rglob("*") if p.is_file())
    restored = path.parent / "restored"
    restored.mkdir()
    with ZipFile(path) as archive:
        files = [info for info in archive.infolist() if not info.is_dir()]
        if sorted(info.filename for info in files) != expected:
            raise ValueError("LOCK_ARCHIVE_FILE_CENSUS_MISMATCH")
        for info in files:
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("LOCK_ARCHIVE_SYMLINK")
            target = restored / info.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))

    if daily.digest(restored / "stage_manifest.json") != daily.digest(original / "stage_manifest.json"):
        raise ValueError("LOCK_STAGE_MANIFEST_CHANGED")
    daily.verify_manifest(restored, "stage_manifest.json")
    daily.verify_manifest(restored / "history")
    daily.verify_nhl_transport(restored)
    if (restored / "history/.collector.lock").read_bytes() != b"":
        raise ValueError("LOCK_COLLECTOR_CONTENT_CHANGED")
    if (restored / "history/dependency.lock").read_bytes() != b"retained evidence":
        raise ValueError("LOCK_DEPENDENCY_CONTENT_CHANGED")


def readback(repo, run_id, run_attempt, artifact_id, digest, original, output):
    if min(run_id, run_attempt, artifact_id) <= 0 or not daily.SHA.fullmatch(digest):
        raise ValueError("LOCK_UPLOAD_RECEIPT_INVALID")
    name = f"contract-lockfile-{run_id}-{run_attempt}"
    endpoint = f"repos/{repo}/actions/artifacts/{artifact_id}"
    output.mkdir()
    for attempt, delay in enumerate((0, 10, 20), start=1):
        if delay:
            time.sleep(delay)
        directory = output / str(attempt)
        directory.mkdir()
        print(f"Lock readback {attempt}/3: {name}, artifact {artifact_id}", flush=True)
        try:
            metadata = json.loads(api(endpoint))
            if (metadata.get("name") != name or metadata.get("id") != artifact_id
                    or metadata.get("workflow_run", {}).get("id") != run_id
                    or metadata.get("expired") is not False):
                raise ValueError("LOCK_ARTIFACT_IDENTITY_MISMATCH")
            if metadata.get("digest") != f"sha256:{digest}":
                raise ValueError("LOCK_ARTIFACT_METADATA_DIGEST_MISMATCH")
            payload = api(endpoint + "/zip")
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            # gh includes the HTTP status in stderr; log the code without printing redirect URLs.
            match = re.search(rb"HTTP (\d{3})", exc.stderr or b"")
            status = int(match.group(1)) if match else None
            if status in (400, 401, 403, 410, 422):
                raise RuntimeError(f"LOCK_ARTIFACT_REQUEST_REJECTED:HTTP_{status}") from exc
            print(f"Lock readback {attempt}/3 transport failed ({status or type(exc).__name__})", flush=True)
            if attempt == 3:
                raise RuntimeError("EXACT_REGRESSION_ARTIFACT_READBACK_REQUIRED") from exc
            continue

        archive = directory / "fixture.zip"
        archive.write_bytes(payload)
        verify_archive(archive, digest, original)
        print(f"LOCKFILE_ARTIFACT_ROUNDTRIP_PASS attempt={attempt} sha256={digest}", flush=True)
        return


if __name__ == "__main__":
    readback(os.environ["GITHUB_REPOSITORY"], int(os.environ["GITHUB_RUN_ID"]),
             int(os.environ["GITHUB_RUN_ATTEMPT"]), int(os.environ["LOCK_ARTIFACT_ID"]),
             os.environ["LOCK_ARCHIVE_SHA256"], Path("artifact-contract-fixture"),
             Path("artifact-contract-readback"))
