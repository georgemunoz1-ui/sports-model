"""Apply the reviewed collector change to a private copy of the pinned CBB tree."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile


PATCH = Path(__file__).with_name("cbb_reviewed_identity.patch")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@contextmanager
def reviewed_identity_checkout(checkout, stage, expected_commit):
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if commit != expected_commit:
        raise ValueError("CBB_COMMIT_PIN_MISMATCH")
    with tempfile.TemporaryDirectory(prefix="cbb-identity-") as tmp:
        # Clone the pinned Git objects locally; the source checkout is never edited.
        work = Path(tmp) / "native"
        subprocess.run(["git", "clone", "--quiet", "--local", "--no-hardlinks", "--no-checkout",
                        str(Path(checkout).resolve()), str(work)], check=True)
        subprocess.run(["git", "checkout", "--quiet", "--detach", commit], cwd=work, check=True)
        collector = work / "scripts" / "capture_cbb_daily.py"
        before = sha(collector)
        patch = stage / PATCH.name
        shutil.copyfile(PATCH, patch)
        subprocess.run(["git", "apply", "--index", str(patch.resolve())], cwd=work, check=True)
        changed = subprocess.check_output(["git", "diff", "--cached", "--name-only"], cwd=work, text=True)
        if changed.splitlines() != ["scripts/capture_cbb_daily.py"]:
            raise ValueError("CBB_IDENTITY_PATCH_MUST_ONLY_CHANGE_COLLECTOR")
        yield work, {"base_commit": commit, "patch_file": patch.name, "patch_sha256": sha(patch),
                     "base_collector_sha256": before, "effective_collector_sha256": sha(collector)}
