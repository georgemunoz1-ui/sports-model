"""Bind exact operator-supplied bytes to a daily run. Product policy needs its own schema."""
from datetime import date
import hashlib
import os
from pathlib import Path
import re


def binding(day, *, repo, output=None, env=None):
    """Read this date's file from the run checkout and compare an independent digest."""
    env = os.environ if env is None else env
    mode = env.get("RUN_MANIFEST_MODE") or "local_diagnostic"
    expected = env.get("RUN_MANIFEST_SHA256", "")
    if mode in {"local_diagnostic", "diagnostic"}:
        if expected or (mode == "local_diagnostic" and env.get("VALIDATED_ATTEMPT")):
            raise ValueError("MANIFEST_MODE_CONFLICT")
        return {"status": "DIAGNOSTIC_UNBOUND", "sha256": None, "schema_validated": False}
    if mode != "required":
        raise ValueError("MANIFEST_MODE_INVALID")
    if not expected:
        raise ValueError("MANIFEST_REQUIRED")
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("MANIFEST_INVALID")
    relative = Path("data/run_start_manifests") / (day + ".manifest")
    path = repo / relative
    if path.resolve() != repo.resolve() / relative:
        raise ValueError("MANIFEST_INVALID: symlink")
    if not path.is_file():
        raise ValueError("MANIFEST_REQUIRED: " + str(relative))
    raw = path.read_bytes()
    if not raw or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("MANIFEST_INVALID: empty or SHA-256 mismatch")
    if output is not None:
        with (output / "run_start.manifest").open("xb") as dest:
            dest.write(raw)
    return {"status": "EXACT_BYTES_BOUND", "sha256": expected, "schema_validated": False}


def verify_stage(root, receipt, expected):
    """The finalizer and registration writer validate downloaded bytes independently."""
    if receipt.get("run_start_manifest") != expected:
        raise ValueError("STAGE_RUN_START_MANIFEST_BINDING")
    path = root / "run_start.manifest"
    if expected["sha256"] is None and (path.exists() or path.is_symlink()):
        raise ValueError("DIAGNOSTIC_UNEXPECTED_RUN_START_MANIFEST")
    if expected["sha256"] is not None:
        if (not path.is_file() or path.is_symlink()
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected["sha256"]):
            raise ValueError("STAGE_RUN_START_MANIFEST_READBACK")
