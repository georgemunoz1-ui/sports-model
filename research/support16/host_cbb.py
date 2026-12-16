"""Hosted-only, December 16 CBB research capture. No registration or publication.

Use the clean Actions dispatch checkout as cwd, with a second checkout of
NATIVE at cbb-research. Install both requirements-consolidated.txt files under
Python 3.12. run(Path(...)) takes a job-specific directory below RUNNER_TEMP.
Only curated scratch outputs go into outdir/cbb. Raw public capture files stay
in a separate scratch directory for the duration of the hosted job.

The procedure is frozen. Fresh source clocks, inputs and results belong only
to this invocation. They cannot reconstruct or replace an earlier prediction.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import file_digest, sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

DAY = "2026-12-16"
NATIVE = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
MODEL = "cbb.men.d1.opponent_adjusted_score_residual.v1.research"
PINS = {
    "daily_card_workflow.py": "b47e7b0b0683bce83cdc240e0a0dd4662af52453ece50d1a2c426715ccc04b69",
    "cbb_identity_checkout.py": "e498da293097cfa2f9b2a1e15097043db9f3eef9025277e5ae6128443126e46a",
    "cbb_history_capture.py": "e96730ac2eef6e5ad5e6d490847925c1f51b23c09e715815f50f75e0a23b25e5",
    "cbb_reviewed_identity.patch": "50ef5652f81ca39e72b66edb3da5db7d9e3d35943d176d48351a091a6657d847",
    "daily_fixture_coverage.py": "ed944b96107f953d31e543ca83213faa6181a20bf68933157f40fabe86ce862d",
    "forecast_provenance.py": "01f44ede1f3042a97e4155c71be43d09391c9d347f38238636635e9d6ab86032",
}


def _require(value, reason):
    if not value:
        raise ValueError("CBB_" + reason)


def _digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _write(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def _check_row(row, native, generated):
    import numpy as np

    event = row["event_id"]
    _require(re.fullmatch(r"CBB:[0-9]+", event), "EVENT_ID")
    _require(row["model_id"] == MODEL and row["settlement"] == "FULL_GAME_INCLUDING_OVERTIME"
             and row["action_authority"] is False and row["qualification"] == "NO_PICK"
             and row["source_status"] == "STATUS_SCHEDULED", "PRODUCT_SCOPE")
    _require(generated < min(datetime.fromisoformat(t) for t in (
        row["start_time_utc"], row["pregame_cutoff_utc"],
        row["schedule_reconciliation"]["ncaa_start_time_utc"])), "PREGAME_CLOCK")
    for product in ("margin", "total"):
        law = row["distributions"][product]
        values, masses = law["support"], law["masses"]
        _require(values and len(values) == len(masses)
                 and all(type(v) is int for v in values)
                 and all(math.isfinite(p) and p >= 0 for p in masses)
                 and math.isclose(math.fsum(masses), 1.0), "ANALYTICAL_LAW")
    sim = row["simulation"]
    path = native / (event.split(":")[1] + ".npz")
    _require(sim["file"] == path.name and sim["n"] == 100000
             and sim["rng"] == "numpy.PCG64" and type(sim["seed"]) is int
             and _digest(path) == sim["sha256"], "DRAW_IDENTITY")
    with np.load(path, allow_pickle=False) as archive:
        _require(sorted(archive.files) == ["away", "home"], "DRAW_MEMBERS")
        home, away = archive["home"], archive["away"]
        _require(home.shape == away.shape == (100000,) and home.dtype == away.dtype == "<i4"
                 and not np.any((home == away) | (home < 0) | (away < 0))
                 and 0 <= row["p_home_win"] <= 1
                 and float((home > away).mean()) == row["p_home_win_sim"]
                 and sha256(np.column_stack((home, away)).tobytes()).hexdigest()
                 == sim["packed_pair_sha256"], "DRAW_CONTENT")
    return "native/" + path.name


def _collect(stage, dest, rc):
    def read(name):
        return json.loads((stage / name).read_bytes())

    manifest = read("stage_manifest.json")
    actual = {}
    for path in stage.rglob("*"):
        _require(not path.is_symlink(), "STAGE_SYMLINK")
        if path.is_file() and path != stage / "stage_manifest.json":
            actual[str(path.relative_to(stage))] = _digest(path)
    _require(actual == manifest, "STAGE_MANIFEST")
    receipt = read("stage_receipt.json")
    status = receipt["status"]
    _require((rc, status) in ((0, "VERIFIED_NATIVE_OUTPUT"), (2, "PARTIAL_NATIVE_OUTPUT")),
             "NATIVE_STAGE_" + status)
    _require(receipt["stage"] == "cbb" and receipt["date"] == DAY and receipt["cbb_code_sha"] == NATIVE
             and receipt["code_sha"] == os.environ["GITHUB_SHA"]
             and receipt["run_id"] == os.environ["GITHUB_RUN_ID"]
             and receipt["run_attempt"] == os.environ["GITHUB_RUN_ATTEMPT"]
             and receipt["producer"]["execution"] == "github_actions"
             and receipt["research_only"] is True and receipt["official_units"] == 0
             and receipt["market_comparison"] == "NOT_PERFORMED"
             and all(receipt[k] is False for k in ("action_authority", "market_overlay",
                     "registration_eligible", "publication_eligible", "official_release")), "RESEARCH_ONLY")
    card = read("native/card.json")
    verifier = read("verification.json")
    rows = [r for r in card["forecasts"] if r["forecast_status"] == "FORECAST_GENERATED"]
    _require(card["date"] == DAY and card["league"] == "CBB" and card["model"]["model_id"] == MODEL
             and all(card[k] is False for k in ("action_authority", "market_input",
                     "canonical_registration", "official_release_eligible"))
             and receipt["card_sha256"] == verifier["card_sha256"] == manifest["native/card.json"]
             and receipt["provenance_sha256"] == manifest["stage-provenance.json"]
             and verifier["status"] == "PASS" and verifier["action_authority"] is False
             and verifier["qualification"] == "DIAGNOSTIC_ONLY"
             and len({r["event_id"] for r in card["forecasts"]}) == len(card["forecasts"])
             == card["scheduled"] == receipt["native_scheduled"] == verifier["frozen_rows"]
             and [r["event_id"] for r in rows] == receipt["verified_event_ids"]
             and len(rows) == card["forecast_count"] == verifier["forecasts_replayed"]
             == receipt["native_forecast_count"] and len(rows) * 100000
             == receipt["retained_paired_draws_verified"] == verifier["paired_draws_replayed"],
             "NATIVE_VERIFICATION")
    generated = datetime.fromisoformat(card["generated_at_utc"])
    _require(datetime.fromisoformat(card["as_of_utc"]) <= generated, "ISSUE_CLOCK")
    files = ["native/card.json", "verification.json", "stage_receipt.json", "stage-provenance.json",
             "inputs/manifest.json", "inputs/history-ref.json", "reconciliation/manifest.json",
             "reconciliation/coverage.json", "cbb_reviewed_identity.patch"]
    files.extend(_check_row(row, stage / "native", generated) for row in rows)
    summary = dict(league="CBB", date=DAY, model=MODEL, native_revision=NATIVE, status=status,
                   exit_code=rc, scheduled=card["scheduled"], generated=len(rows),
                   held_or_excluded=card["scheduled"]-len(rows), paired_draws=len(rows)*100000,
                   as_of_utc=card["as_of_utc"], generated_at_utc=card["generated_at_utc"],
                   capture="NEW_HOSTED_RESEARCH_ONLY", original_issue_replay=False,
                   market_input=False, action_authority=False, registration_eligible=False,
                   publication_eligible=False, official_units=0, qualification="NO_PICK",
                   stage_manifest_sha256=_digest(stage / "stage_manifest.json"))
    # Export an explicit subset only. No raw scoreboards, logs, caches or repository files.
    for name in files:
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(stage / name, path)
        _require(_digest(path) == manifest[name], "EXPORT_HASH")
    _write(dest / "summary.json", summary)
    _write(dest / "manifest.json", {name: _digest(dest / name) for name in files+["summary.json"]})
    return summary


def run(outdir: Path) -> dict:
    """Issue only through the public research-only CBB subcommand on the actual Pacific day."""
    _require(os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
             and all(os.getenv(k) for k in ("RUNNER_TEMP", "GITHUB_SHA", "GITHUB_RUN_ID",
                                              "GITHUB_RUN_ATTEMPT")), "HOSTED_ONLY")
    _require(datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat() == DAY, "LIVE_DAY_REQUIRED")
    scratch = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    base = Path(outdir).resolve()
    _require(base != scratch and base.is_relative_to(scratch), "SCRATCH_REQUIRED")
    root = Path.cwd().resolve()
    native = root / "cbb-research"
    for name, pin in PINS.items():
        _require(_digest(root / "scripts" / name) == pin, "PUBLIC_CODE_PIN_" + name)
    base.mkdir(parents=True, exist_ok=True)
    dest = base / "cbb"
    _require(not dest.exists() and not dest.is_symlink(), "OUTPUT_ALREADY_EXISTS")
    work = Path(tempfile.mkdtemp(prefix="cbb-hosted-", dir=scratch))
    stage = work / "stage"
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "LD_LIBRARY_PATH", "GITHUB_SHA",
           "GITHUB_ACTIONS", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_EVENT_NAME",
           "GITHUB_REPOSITORY", "VALIDATED_ATTEMPT") if k in os.environ}
    env.update(HOME=str(work), TMPDIR=str(work), XDG_CACHE_HOME=str(work/"cache"),
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", GIT_TERMINAL_PROMPT="0",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0", DAILY_NATIVE_SCOPE="research_only")
    cmd = [sys.executable, "-B", "scripts/daily_card_workflow.py", "cbb", "--date", DAY,
           "--checkout", str(native), "--output", str(stage)]
    with (work / "native.log").open("xb") as log:
        rc = subprocess.run(cmd, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                            check=False).returncode
    _require((stage / "stage_receipt.json").is_file(), "NO_STAGE_RECEIPT")
    export = work / "validated"
    summary = _collect(stage, export, rc)
    export.rename(dest)
    return summary
