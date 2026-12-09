"""Capture daily inputs for the pinned CBB procedure using the public Git branch reference."""
import argparse
from datetime import date
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


HISTORY_REPO = "sportsdataverse/hoopR-mbb-data"
URL = f"https://github.com/{HISTORY_REPO}.git"
REF = "refs/heads/main"
NATIVE_SHA256 = "72efa14a7b2832d92326af8c965861d3ad2bfe926d67fae267dc9f0fdb1de3ae"


def public_revision():
    # The runner's repository credentials do not participate in public ref discovery.
    env = {key: os.environ[key] for key in ("PATH", "LANG", "https_proxy", "HTTPS_PROXY", "NO_PROXY") if key in os.environ}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    command = ["git", "-c", "credential.helper=", "ls-remote", "--exit-code", "--refs", URL, REF]
    with tempfile.TemporaryDirectory() as isolated:
        for attempt in range(3):
            try:
                result = subprocess.run(command, cwd=isolated, env=env, text=True, capture_output=True,
                                        check=True, timeout=20)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                if attempt == 2:
                    raise
                time.sleep(1 + attempt)
                continue
            match = re.fullmatch(r"([0-9a-f]{40})\trefs/heads/main\n?", result.stdout)
            if match is None or int(match[1], 16) == 0:
                raise ValueError("MALFORMED_CBB_HISTORY_REFERENCE")
            return match[1]


def load_pinned_capture(checkout):
    path = checkout / "scripts/cbb_shadow.py"
    if hashlib.sha256(path.read_bytes()).hexdigest() != NATIVE_SHA256:
        raise ValueError("CBB_INPUT_PROCEDURE_PIN_MISMATCH")
    spec = importlib.util.spec_from_file_location("native_cbb_capture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if module.HISTORY_REPO != HISTORY_REPO:
        raise ValueError("CBB_HISTORY_SOURCE_MISMATCH")
    return module


def capture(native, day, dest):
    # This module instance is private to the capture subprocess. Keep its source, download
    # loop, filenames, original receipts, native issuance and independent verifier untouched.
    upstream = native.remote
    original_lookup = f"https://api.github.com/repos/{HISTORY_REPO}/branches/main"
    reference = {}

    def public_input(url):
        if url != original_lookup:
            return upstream(url)
        if reference:
            raise ValueError("MULTIPLE_CBB_HISTORY_HEAD_QUERIES")
        head = public_revision()
        reference.update(transport="git-ls-remote", url=URL, ref=REF, sha=head, observed_at_utc=native.now().isoformat())
        return json.dumps({"commit": {"sha": head}}).encode()

    native.remote = public_input
    try:
        native.capture(day, dest)
    finally:
        native.remote = upstream
    year = day.year + int(day.month >= 7)
    name = f"mbb_schedule_{year}.parquet"
    if not reference:
        raise ValueError("CBB_HISTORY_HEAD_UNUSED")
    target = f"https://raw.githubusercontent.com/{HISTORY_REPO}/{reference['sha']}/mbb/schedules/parquet/{name}"
    rows = json.loads((dest / "manifest.json").read_bytes())["entries"]
    if [r["url"] for r in rows if r["file"] == name and r["kind"] == "history"] != [target]:
        raise ValueError("CBB_CURRENT_HISTORY_REF_BINDING")
    for row in rows:
        if hashlib.sha256((dest / row["file"]).read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("CBB_CAPTURE_BYTES_CHANGED")
    native.write(dest / "history-ref.json", dict(reference, source_manifest_sha256=
                 hashlib.sha256((dest / "manifest.json").read_bytes()).hexdigest()))

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--checkout", type=Path, required=True)
    p.add_argument("--inputs", type=Path, required=True)
    p.add_argument("--date", type=date.fromisoformat, required=True)
    a = p.parse_args()
    capture(load_pinned_capture(a.checkout.resolve()), a.date, a.inputs)
