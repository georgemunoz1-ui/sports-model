#!/usr/bin/env python3
"""Run the reviewed NFL research procedure with a recovered, independently pinned seed.

The native checkout is immutable. New state descendants use fresh captured sources.
This helper grants no canonical registration, publication, promotion or wagering.
"""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ProcessPoolExecutor
import csv
import datetime as dt
import fcntl
import gzip
import hashlib
import importlib.util
import io
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CHECKOUT_SHA = "4b6422951165834aa2216a332fc5a4849222ca20"
SEED_ID = "72faec9a724ccb04fa3eb90d953a0b884874dc81fb73b9abc0d4ea5548b7ab67"
SEED_GZIP_SHA256 = "a2e659fe87ee4c9cccd0dac2c03927c9d5daa485ed244a73b51aa8b3e385b60d"
PROVENANCE_SHA256 = "dbe3f6e5ca02e0dd64cf398e7ceded2befcc968a90ab2c3ad364a2d3ac127619"
SEED_BYTES = 9400354
WRAPPER_SHA256 = "0233c8e6dd12314ce0d67dcb753333501c437fb845c1e2b1959353dd920cafac"
MODEL_FILE_SHA256 = "a1fc0436a3e3d4f76d7b7fe9b480314fbb20804e3b9d29288f64913935a80322"
MODEL_SHA256 = "c1cdf49dbb1a98bbf2b3d4286042a316c132dc7d472f3138c3bbbb1e0cb1c3cd"
MODEL_ID = "nfl.integrated_context.qb.v1.research"
CODE_PINS = {
    "assimilation.py": "9cfe2af178382326741be0197e2f19f84e32c132014a4677b55506919c052898",
    "base_features.py": "f017a95578e056c1da799aaf29d218bf46bd480fbb4d214ecaad120f7f88cf68",
    "qb_assimilation.py": "33667fa0375a1d151ec2a450c497e219cc0d099472e603f1ad6d4814abfef51c",
    "starter_adjudication.py": "fe842a3dfee5f959502c7ea43fbe235483019e09b6154e444cbe6fefe3c8bce8",
    "weekly_state.py": "41e87fa081cbc2fe7625571f3a46f797bdaecc0dad9329676fea805059c6f71f",
}
SOURCE_BASE = "https://github.com/nflverse/nflverse-data/releases/download/pbp/"


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def verified_seed(seed_dir):
    """Use code-owned trust pins, never a hash supplied by the candidate packet."""
    seed_dir = Path(seed_dir)
    archive, provenance = seed_dir / "reviewed-seed.json.gz", seed_dir / "provenance.json"
    if any(p.is_symlink() or not p.is_file() for p in (archive, provenance)):
        raise ValueError("NFL_REVIEWED_SEED_FILES_REQUIRED")
    provenance_bytes = provenance.read_bytes()
    if sha256(provenance_bytes) != PROVENANCE_SHA256:
        raise ValueError("NFL_SEED_PROVENANCE_PIN_MISMATCH")
    record = json.loads(provenance_bytes)
    compressed = archive.read_bytes()
    if sha256(compressed) != SEED_GZIP_SHA256:
        raise ValueError("NFL_SEED_ARCHIVE_PIN_MISMATCH")
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        raw = stream.read(SEED_BYTES + 1)
    if len(raw) != SEED_BYTES or sha256(raw) != SEED_ID:
        raise ValueError("NFL_SEED_NATIVE_PIN_MISMATCH")
    seed = json.loads(raw)
    if (seed.get("kind") != "seed" or seed.get("completed_week") != 0
            or seed.get("season") != 2026 or seed.get("consumed_game_ids") != []
            or seed.get("code") != CODE_PINS or seed.get("model_sha256") != MODEL_SHA256
            or seed.get("action_authority") is not False or seed.get("research_only") is not True
            or record.get("seed_id") != SEED_ID or record.get("native_code_commit") != CHECKOUT_SHA):
        raise ValueError("NFL_SEED_IDENTITY_CONTRACT")
    return raw, record


WEEK12_SEED_ID = "35fc61cd06b1feace7d482bc7f2e2ec35b3000d6158f3b72105296ded7d96108"
WEEK12_REVIEW_SHA256 = "d16387fd6e47f9f1c3b6993a8ef77847bd95adcc5f8c82119ccad0172e8c3aac"


def requires_week12_review(week, schedule_text):
    """Apply the evidence only to the unresolved Week 12 New England away starter."""
    if week <= 12:
        return False
    rows = [row for row in csv.DictReader(io.StringIO(schedule_text))
            if row["game_id"] == "2026_12_NE_LAC"]
    if len(rows) != 1 or (rows[0]["away_team"], rows[0]["home_team"]) != ("NE", "LAC"):
        raise ValueError("NFL_WEEK12_EVENT_SOURCE_CHANGED")
    starter = rows[0]["away_qb_id"]
    if starter == "00-0039851":
        return True
    if starter == "00-0038476":
        return False
    raise ValueError("NFL_WEEK12_STARTER_SOURCE_CHANGED")


def restore_seed(seed_dir, destination, *, week12_review=False):
    raw, record = verified_seed(seed_dir)
    if week12_review:
        source = Path(seed_dir) / "week12-adjudication.json.gz"
        if source.is_symlink() or not source.is_file():
            raise ValueError("NFL_WEEK12_REVIEW_PIN")
        review_bytes = source.read_bytes()
        if sha256(review_bytes) != WEEK12_REVIEW_SHA256:
            raise ValueError("NFL_WEEK12_REVIEW_PIN")
        review = json.loads(gzip.decompress(review_bytes))
        seed = json.loads(raw)
        seed["starter_adjudications"].append(review)
        seed["cutoff_utc"] = review["reviewed_at_utc"]
        raw = json.dumps(seed, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if sha256(raw) != WEEK12_SEED_ID:
            raise ValueError("NFL_WEEK12_SEED_PIN")
        record = {"seed_id": WEEK12_SEED_ID, "parent_seed_id": SEED_ID,
                  "adjudication_sha256": WEEK12_REVIEW_SHA256,
                  "reviewed_at_utc": review["reviewed_at_utc"], "action_authority": False}
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "objects").mkdir()
    with (destination / "objects" / (record["seed_id"] + ".json")).open("xb") as stream:
        stream.write(raw)
    with (destination / "HEAD").open("x") as stream:
        stream.write(record["seed_id"] + "\n")
    (destination / "LOCK").touch(exist_ok=False)
    return record


def verify_checkout(checkout):
    checkout = Path(checkout).resolve()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if head != CHECKOUT_SHA:
        raise ValueError("NFL_RESEARCH_CHECKOUT_PIN_MISMATCH")
    changed = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=checkout, text=True)
    if changed.strip():
        raise ValueError("NFL_NATIVE_CHECKOUT_MODIFIED")
    for filename, expected in CODE_PINS.items():
        path = checkout / "models/nfl/contextual" / filename
        if path.is_symlink() or sha256(path.read_bytes()) != expected:
            raise ValueError("NFL_NATIVE_SOURCE_PIN_MISMATCH:" + filename)
    model = checkout / "data/nfl/contextual_v1/model_packed.json"
    if model.is_symlink() or sha256(model.read_bytes()) != MODEL_FILE_SHA256:
        raise ValueError("NFL_SELECTED_MODEL_FILE_PIN_MISMATCH")
    return checkout


def verified_wrapper(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("NFL_VERIFIED_TRACE_WRAPPER_REQUIRED")
    raw = path.read_bytes()
    if sha256(raw) != WRAPPER_SHA256:
        raise ValueError("NFL_TRACE_WRAPPER_PIN_MISMATCH")
    return raw


def install_wrapper(checkout):
    raw = verified_wrapper(ROOT / "scripts/daily_nfl_verified_inference.py")
    target = checkout / "scripts" / ("daily_nfl_inference_" + WRAPPER_SHA256 + ".py")
    # Multiple attempts may share this checkout. Never replace an earlier wrapper.
    with tempfile.NamedTemporaryFile(dir=target.parent) as tmp:
        tmp.write(raw)
        tmp.flush()
        try:
            os.link(tmp.name, target)
        except FileExistsError:
            verified_wrapper(target)
    return target


def verify_runtime_origins(checkout):
    """Refuse imports from main or another research checkout in this worker."""
    checkout = Path(checkout).resolve()
    for name, module in tuple(sys.modules.items()):
        if name.split(".", 1)[0] not in {"models", "pipelines", "sports", "scripts"}:
            continue
        locations = list(getattr(module, "__path__", []))
        if getattr(module, "__file__", None):
            locations.append(module.__file__)
        if any(not Path(path).resolve().is_relative_to(checkout) for path in locations):
            raise ValueError("NFL_MIXED_RUNTIME_IMPORT:" + name)


def load_common(checkout):
    # Import the orchestration utilities under a standalone name, without opening
    # a main-tree scripts namespace. Its module-level imports are stdlib only.
    spec = importlib.util.spec_from_file_location("_daily_nfl_common", ROOT / "scripts/daily_card_workflow.py")
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    excluded = {ROOT.resolve(), (ROOT / "scripts").resolve(), Path(checkout).resolve()}
    sys.path[:] = [str(checkout)] + [p for p in sys.path
                                   if Path(p or os.getcwd()).resolve() not in excluded]
    verify_runtime_origins(checkout)
    return common


class InferenceInterrupted(RuntimeError):
    """A terminated worker may resume only within the original inference budget."""


def memory_snapshot():
    """Read the worker's inherited cgroup v2 counters. They cover its entire cgroup."""
    try:
        membership = next(line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines()
                          if line.startswith("0::"))
        group = Path(membership)
        if ".." in group.parts or not group.is_absolute():
            return None
        for entry in Path("/proc/self/mountinfo").read_text().splitlines():
            mount, _, fs = entry.partition(" - ")
            if not fs.startswith("cgroup2 "):
                continue
            _, _, _, mount_root, mount_point, *_ = mount.split()
            if not group.is_relative_to(mount_root):
                continue
            directory = Path(mount_point) / group.relative_to(mount_root)
            events = dict(line.split() for line in (directory / "memory.events").read_text().splitlines())
            sample = {"cgroup": membership, "event_scope": "cgroup_and_descendants",
                      "oom_kill": int(events["oom_kill"])}
            for key in ("memory.current", "memory.max", "memory.peak"):
                try:
                    value = (directory / key).read_text().strip()
                    sample[key] = value if value == "max" else int(value)
                except (OSError, ValueError):
                    pass
            return sample
    except (OSError, ValueError, KeyError, StopIteration):
        pass
    return None


def run_command(label, args, checkout, output, env, timeout=1200):
    commands = output / "commands"
    commands.mkdir(exist_ok=True)
    stdout, stderr = commands / (label + ".stdout.log"), commands / (label + ".stderr.log")
    started = time.monotonic()
    record = {"argv": list(map(str, args)), "cwd": str(checkout), "started_at_utc": utc_now(),
              "timeout_seconds": timeout}
    record["memory_before"] = memory_snapshot()
    # A SIGKILL of the orchestrator itself cannot execute its finally block.
    write_json(commands / (label + ".start.json"), record)
    print("NFL_NATIVE", json.dumps(record["argv"]), flush=True)
    try:
        with stdout.open("x") as out, stderr.open("x") as err:
            with subprocess.Popen(args, cwd=checkout, env=env, stdout=out, stderr=err) as proc:
                record["pid"] = proc.pid
                write_json(commands / (label + ".pid.json"), {"pid": proc.pid, "started_at_utc": record["started_at_utc"]})
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
        record["returncode"] = proc.returncode
        if proc.returncode < 0:
            record.update(failure="NATIVE_COMMAND_SIGNAL", signal=-proc.returncode)
    except subprocess.TimeoutExpired:
        record.update(returncode=None, failure="NATIVE_COMMAND_TIMEOUT")
    finally:
        before = record["memory_before"]
        after = memory_snapshot()
        record["memory_after"] = after
        record["cgroup_oom_kill_delta"] = (
            after["oom_kill"] - before["oom_kill"]
            if before and after and before["cgroup"] == after["cgroup"]
            and after["oom_kill"] >= before["oom_kill"] else None)
        record.update(finished_at_utc=utc_now(), elapsed_seconds=time.monotonic() - started,
                      stdout_sha256=sha256(stdout.read_bytes()),
                      stderr_sha256=sha256(stderr.read_bytes()))
        write_json(commands / (label + ".receipt.json"), record)
    if record["returncode"] != 0:
        # Full native error remains in immutable per-command logs.
        print(stderr.read_text()[-6000:], file=sys.stderr, flush=True)
        message = "NFL_NATIVE_COMMAND_FAILED:" + label + ":" + str(record["returncode"])
        if record["returncode"] in {None, -signal.SIGKILL, -signal.SIGTERM}:
            raise InferenceInterrupted(message)
        raise RuntimeError(message)
    return stdout


def resume_store(prior, schedule_record, inputs, seed_id, week):
    # The trusted seed and the live provider census are independently derived
    # again. A checkpoint path or a self-reported success is never proof of state.
    if prior.is_symlink() or not prior.is_dir():
        raise ValueError("NFL_RESUME_STAGE_REQUIRED")
    if json.loads((prior / "schedule.json").read_bytes()) != schedule_record:
        raise ValueError("NFL_RESUME_SCHEDULE_CONFLICT")
    if json.loads((prior / "input_binding.json").read_bytes()) != inputs:
        raise ValueError("NFL_RESUME_INPUT_CONFLICT")
    binding = json.loads((prior / "state_binding.json").read_bytes())
    store = Path(binding.get("reused_state_store", prior / "state"))
    state_id = binding["state_id"]
    if (not store.is_absolute() or store.is_symlink() or (store / "HEAD").is_symlink()
            or binding["completed_week"] != week - 1 or binding["selected_model_changed"] is not False
            or binding["seed_id"] != seed_id or binding["native_code_sha"] != CHECKOUT_SHA
            or (store / "HEAD").read_text().strip() != state_id):
        raise ValueError("NFL_RESUME_STATE_CONFLICT")
    return store, state_id, binding["consumed_games"]


def verify_resume_sources(ws, store, state_id, seed_id, week, schedule_receipt, pbp_receipt):
    # load_verified replays transitions. Additionally require each descendant to
    # have been built from this run's exact captures, as in the fresh advance loop.
    for completed in range(week - 1, 0, -1):
        node = ws._get(store, state_id)
        if (node["completed_week"] != completed or node["research_only"] is not True
                or node["action_authority"] is not False
                or node["schedule_source"]["receipt"] != schedule_receipt
                or node["pbp_source"]["receipt"] != pbp_receipt):
            raise ValueError("NFL_RESUME_TRANSITION_BINDING")
        state_id = node["parent_id"]
    if state_id != seed_id:
        raise ValueError("NFL_RESUME_SEED_CONFLICT")


def lock_snapshot(fd, timeout=30):
    # A killed writer releases flock in the kernel. A still-running writer owns
    # its lock; do not clear it or wait past the bounded recovery window.
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TimeoutError("NFL_CHECKPOINT_WRITER_STILL_ACTIVE")
            time.sleep(0.05)


def copy_resume_snapshot(prior, output):
    """Copy only atomic commits under the worker's lock. Leave the source read-only."""
    journal = prior / "inference-checkpoints"
    fd = os.open(prior, os.O_RDONLY | os.O_DIRECTORY)
    try:
        lock_snapshot(fd)
        card = prior / "card"
        if not journal.exists() and not journal.is_symlink():
            # A legacy SIGKILL can leave a partial card at the final path.
            receipt = card / "fresh_run_receipt.json"
            if receipt.exists() and json.loads(receipt.read_bytes()).get("forecast_consumption_verified"):
                raise ValueError("NFL_LEGACY_CARD_ALREADY_VERIFIED")
            return
        if journal.is_symlink() or not journal.is_dir():
            raise ValueError("NFL_RESUME_CHECKPOINT_ROOT")
        with tempfile.TemporaryDirectory(dir=output, prefix="pending-snapshot-") as tmp:
            snapshot = Path(tmp) / "inference-checkpoints"
            snapshot.mkdir()
            for name in ("session", "events"):
                checked_copytree(journal / name, snapshot / name)
            snapshot.rename(output / "inference-checkpoints")
            # A controller may die after the worker commits its card. Carry the
            # exact card forward for verification before exposing the final path.
            if not card.exists() and (prior / "retained-card").exists():
                card = prior / "retained-card"
            if not card.exists():
                # The process group may have died after sealing a valid card but
                # before its final rename. The worker verifies the copy against the
                # frozen session, every event commit and all native receipts.
                sealed = list(journal.glob("assemblies-*/pending-*/card/manifest.json"))
                if len(sealed) > 1:
                    raise ValueError("NFL_MULTIPLE_SEALED_CARDS")
                if sealed:
                    card = sealed[0].parent
                    if any(p.is_symlink() for p in (card.parent, card.parent.parent)):
                        raise ValueError("NFL_RESUME_CHECKPOINT_SYMLINK")
            if checked_copytree(card, Path(tmp) / "card"):
                if not (output / "inference-checkpoints/session").is_dir():
                    raise ValueError("NFL_COMPLETED_CARD_SESSION_REQUIRED")
                (Path(tmp) / "card").rename(output / "retained-card")
    finally:
        os.close(fd)


def checked_copytree(source, target):
    if source.is_symlink() or any(p.is_symlink() for p in source.rglob("*")):
        raise ValueError("NFL_RESUME_CHECKPOINT_SYMLINK")
    if source.exists():
        shutil.copytree(source, target)
        return True
    return False


def distinct_stage(prior, output):
    if prior is None:
        return
    old_root, new_root = prior.resolve(), output.resolve()
    if prior.is_symlink() or old_root.is_relative_to(new_root) or new_root.is_relative_to(old_root):
        raise ValueError("NFL_DISTINCT_RESUME_STAGE_REQUIRED")


def prepare_state(day, inputs, output, checkout, prior):
    checkout = verify_checkout(checkout)
    d = load_common(checkout)
    d.validate_date(day)
    root = Path(inputs).resolve() / "operational"
    output = Path(output).resolve()
    d.verify_manifest(root)
    games, schedule_receipt, schedule, season, census = d.nfl_schedule(root, day)
    verify_runtime_origins(checkout)
    schedule_record = {"date": day, "games": games, **census}
    write_json(output / "schedule.json", schedule_record)
    identity = {"nfl_code_sha": CHECKOUT_SHA, "nfl_trace_wrapper_sha256": WRAPPER_SHA256,
                "model_id": MODEL_ID, "model_artifact_sha256": MODEL_SHA256,
                "independent_full_slate_census_verified": False, "market_comparison": "NOT_PERFORMED"}
    if not games:
        return {"status": "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", "native_scheduled": 0,
                "native_forecast_count": 0, "scope": "NFL_REGULAR_SEASON", **identity, **census}
    future = [g for g in games if d.instant(g["start_time_utc"]) > d.now()]
    already_started = sorted(g["event_id"] for g in games if g not in future)
    # A completed original card can be verified after kickoff. Never compute a
    # fresh row under this exception, even if a candidate disappears during copy.
    sealed_candidate = prior is not None and (
        any((prior / name / "manifest.json").is_file() for name in ("card", "retained-card"))
        or any((prior / "inference-checkpoints").glob("assemblies-*/pending-*/card/manifest.json")))
    selected = games if sealed_candidate else future
    if not selected:
        return {"status": "POST_START_NO_NEW_FORECAST", "native_scheduled": len(games),
                "native_forecast_count": 0, "post_start_event_ids": already_started, **identity, **census}
    if {g["gameday"] for g in selected} != {day} or len({g["week"] for g in selected}) != 1:
        raise ValueError("NFL_PACIFIC_EASTERN_OR_WEEK_SCOPE_CONFLICT")
    if season != 2026:
        raise ValueError("NFL_REVIEWED_SEED_SEASON_REVIEW_REQUIRED")
    week = selected[0]["week"]
    use_review = requires_week12_review(week, schedule["text"])
    seed_id = WEEK12_SEED_ID if use_review else SEED_ID
    configured_seed = os.getenv("NFL_WEEKLY_STATE_SEED_SHA256")
    if configured_seed and configured_seed != seed_id:
        raise ValueError("NFL_INDEPENDENT_SEED_PIN_CONFLICT")
    wrapper = install_wrapper(checkout)
    env = {**os.environ, "NFL_WEEKLY_STATE_SEED_SHA256": seed_id,
           "PYTHONPATH": str(checkout), "PYTHONDONTWRITEBYTECODE": "1"}
    for label, script in (("advance-help", checkout / "scripts/advance_nfl_weekly_state.py"),
                          ("prepare-help", checkout / "scripts/prepare_nfl_weekly_events.py"),
                          ("wrapper-help", wrapper)):
        run_command(label, [sys.executable, str(script), "--help"], checkout, output, env)
    from models.nfl.contextual import weekly_state as ws
    from models.nfl.contextual.model import load_artifact
    from models.nfl.contextual.recovered_inference import digest
    from pipelines.cards.selection import select
    verify_runtime_origins(checkout)
    model = load_artifact(checkout / "data/nfl/contextual_v1/model_packed.json")
    if digest(model) != MODEL_SHA256 or select("nfl")["default_model_id"] != MODEL_ID:
        raise ValueError("NFL_SELECTED_MODEL_IDENTITY_CONFLICT")
    filename = "play_by_play_" + str(season) + ".csv"
    pbp_path, pbp_receipt = d.nfl_source(root, filename, SOURCE_BASE + filename)
    schedule_path, _ = d.nfl_source(root, "games.csv", d.NFL_URL)
    receipts = output / "source_receipts"
    write_json(receipts / "schedule.json", schedule_receipt)
    write_json(receipts / "pbp.json", pbp_receipt)
    input_binding = {
        "operational_manifest_sha256": d.digest(root / "manifest.json"),
        "schedule_sha256": schedule_receipt["sha256"], "pbp_sha256": pbp_receipt["sha256"],
        "schedule_retrieved_at_utc": schedule_receipt["retrieved_at_utc"],
        "pbp_retrieved_at_utc": pbp_receipt["retrieved_at_utc"],
        "seed_id": seed_id, "native_code_sha": CHECKOUT_SHA,
        "chain_policy": "NEW_DESCENDANTS_FROM_RETAINED_REVIEWED_SEED_WITH_FRESH_PRIOR_WEEK_SOURCES"}
    write_json(output / "input_binding.json", input_binding)
    if prior is None:
        store, state_id = output / "state", seed_id
        provenance = restore_seed(ROOT / "data/nfl/recovery_seed_20261122", store, week12_review=use_review)
        write_json(output / "seed_provenance.json", provenance)
        seed = ws.load_verified(store, state_id, model, d.now().isoformat(), seed_id)
        if week <= seed["completed_week"] + 1:
            raise ValueError("NFL_FRESH_PRIOR_WEEK_ADVANCE_REQUIRED")
        # The native CLI verifies the full independent week census, source chronology,
        # finals, starter adjudications and every preceding transition. No partial week.
        for completed_week in range(1, week):
            log = run_command("advance-week-" + str(completed_week), [
                sys.executable, str(checkout / "scripts/advance_nfl_weekly_state.py"),
                "--store", str(store), "--schedule", str(schedule_path),
                "--schedule-receipt", str(receipts / "schedule.json"),
                "--parent-id", state_id, "--seed-id", seed_id,
                "--pbp", str(pbp_path), "--pbp-receipt", str(receipts / "pbp.json"),
                "--week", str(completed_week)], checkout, output, env)
            response = json.loads(log.read_text().strip().splitlines()[-1])
            state_id = response["state_id"]
            if (response.get("action_authority") is not False or response.get("research_only") is not True
                    or (store / "HEAD").read_text().strip() != state_id):
                raise ValueError("NFL_ADVANCE_RECEIPT_BINDING")
    else:
        if (prior / "stage_manifest.json").exists():
            d.verify_manifest(prior, "stage_manifest.json")
        store, state_id, consumed = resume_store(prior, schedule_record, input_binding, seed_id, week)
        verify_resume_sources(ws, store, state_id, seed_id, week, schedule_receipt, pbp_receipt)
    state = ws.load_verified(store, state_id, model, d.now().isoformat(), seed_id)
    if state["completed_week"] != week - 1 or state["season"] != season:
        raise ValueError("NFL_STATE_WRONG_SEASON_OR_WEEK")
    if prior is not None and len(state["consumed_game_ids"]) != consumed:
        raise ValueError("NFL_RESUME_GAME_COUNT_CONFLICT")
    d.retain_nfl_schedule(state, root, output / "state_source")
    state_binding = {"state_id": state_id, "seed_id": seed_id, "completed_week": state["completed_week"],
                     "consumed_games": len(state["consumed_game_ids"]), "native_code_sha": CHECKOUT_SHA,
                     "new_descendant_chain": prior is None, "continued_nov22_week10_tip": False,
                     "selected_model_changed": False}
    if prior is not None:
        copy_resume_snapshot(prior, output)
        if sealed_candidate and not (output / "retained-card/manifest.json").is_file():
            raise ValueError("NFL_SEALED_RESUME_CARD_REQUIRED")
        state_binding.update(reused_state_store=str(store), resumed_from=str(prior))
    write_json(output / "state_binding.json", state_binding)
    return {"store": str(store), "state_id": state_id, "seed_id": seed_id, "wrapper": str(wrapper),
            "future": sorted(g["event_id"] for g in selected), "native_schedule_census": len(games),
            "post_start_event_ids": already_started, **identity, **census}


def run_inference(args, checkout, output, env, timeout):
    deadline = time.monotonic() + timeout
    try:
        run_command("fresh-native-inference", args, checkout, output, env, timeout=timeout)
    except InferenceInterrupted:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise
        run_command("resume-native-inference", args, checkout, output, env, timeout=remaining)


def verify_recovered_winner_scope(card, receipt):
    """The pinned recovery worker can hand off binary QB winners only."""
    if card.get("league") != "NFL":
        raise ValueError("NFL_RECOVERY_PRODUCT_LEAGUE")
    references = receipt["inference_traces"]
    by_id = {item["event_id"]: item for item in references}
    rows = [r for r in card["forecasts"] if r.get("forecast_status") == "FORECAST_GENERATED"]
    if (len(by_id) != len(references) or len(rows) != len(by_id)
            or {r["event_id"] for r in rows} != set(by_id)):
        raise ValueError("NFL_RECOVERY_PRODUCT_CENSUS")
    unavailable = {"status": "UNAVAILABLE_FOR_SELECTED_ARM", "reason": "FROZEN_JOINT_RESIDUAL_POOL_IS_COMBINED_SPECIFIC"}
    for row in rows:
        details = row["diagnostics"]
        ref = by_id[row["event_id"]]
        if (row["model_id"] != MODEL_ID or ref["model_id"] != MODEL_ID or details["selected_arm"] != "qb"
                or details["model_id"] != MODEL_ID or details["joint_distribution"] is not None
                or details["score_simulation"] != unavailable or row["simulation"]["joint_scores"] != unavailable
                or any(row.get(k) is not None for k in ("projected_total", "projected_home_points", "projected_away_points"))
                or row.get("total_market") not in (None, "UNSUPPORTED_BY_TIER")):
            raise ValueError("NFL_RECOVERY_BINARY_WINNER_ONLY")
        raw = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if (sha256(raw) != ref["display_row_sha256"] or row["input_snapshot_hash"] != ref["input_snapshot_hash"]
                or row["model_state_config_hash"] != ref["model_state_config_hash"]):
            raise ValueError("NFL_RECOVERY_PRODUCT_RECEIPT_BINDING")


def remaining_after_kickoff(log, games, expected, now):
    """Recognize only a writer-clock refusal followed by order failures."""
    prefix = "ValueError: NFL_CHECKPOINT_INFERENCE_FAILED:"
    lines = log.strip().splitlines()
    if not lines or not lines[-1].startswith(prefix) or len(lines[-1]) > 16384:
        return set()
    try:
        incidents = ast.literal_eval(lines[-1][len(prefix):])
        times = {g["event_id"]: dt.datetime.fromisoformat(g["start_time_utc"]) for g in games}
        if (len(times) != len(games) or not expected <= times.keys()
                or not isinstance(incidents, list) or not incidents):
            return set()
        seen = set()
        for index, issue in enumerate(incidents):
            eid = issue["event_id"]
            detail = "NFL_CHECKPOINT_EVENT_ORDER" if index else "START_CROSSED_BEFORE_PERSISTENCE"
            if (eid in seen or eid not in expected or issue["incident"] != "FORECAST_COVERAGE_BREACH"
                    or issue["detail"] != "ValueError:" + detail or (not index and times[eid] > now)):
                return set()
            seen.add(eid)
        remaining = {eid for eid in expected if times[eid] > now}
        return remaining if remaining <= seen else set()
    except (KeyError, TypeError, ValueError, SyntaxError, RecursionError):
        return set()


def execute(day, inputs, output, checkout, prior=None):
    # State replay loads every weekly object and PBP frame. Release its entire
    # process before starting the inference worker, including allocator caches.
    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
        plan = pool.submit(prepare_state, day, inputs, output, checkout, prior).result()
    if "status" in plan:
        return plan
    d = load_common(checkout)
    store, wrapper = plan.pop("store"), plan.pop("wrapper")
    state_id, seed_id = plan["state_id"], plan["seed_id"]
    expected = set(plan.pop("future"))
    checkpoints = output / "inference-checkpoints"
    retained = output / "retained-card"
    card_dir = retained if retained.exists() else output / "card"
    env = {**os.environ, "NFL_WEEKLY_STATE_SEED_SHA256": seed_id,
           "PYTHONPATH": str(checkout), "PYTHONDONTWRITEBYTECODE": "1"}

    args = [sys.executable, str(wrapper),
        "--store", str(store), "--state-id", state_id, "--seed-id", seed_id,
        "--source-bundles", str(output / "state_source"), "--date", day,
        "--output", str(card_dir), "--simulations", str(d.DRAWS),
        "--checkpoint-dir", str(checkpoints)]
    timeout = 1200 + 180 * len(expected)
    if prior and card_dir != retained and os.getenv("NFL_AUTOMATIC_STAGE_RETRY") == "1":
        start = prior / "commands/fresh-native-inference.start.json"
        if start.is_file():
            issued = json.loads(start.read_bytes())
            elapsed = (d.now() - d.instant(issued["started_at_utc"])).total_seconds()
            if elapsed < 0:
                raise ValueError("NFL_RETRY_CLOCK_CONFLICT")
            timeout = min(timeout, issued["timeout_seconds"] - elapsed)
            if timeout <= 0:
                raise ValueError("NFL_ORIGINAL_INFERENCE_BUDGET_EXHAUSTED")
    deadline = time.monotonic() + timeout
    retry_ids = None
    try:
        run_inference(args, checkout, output, env, timeout)
    except RuntimeError as exc:
        if (str(exc) != "NFL_NATIVE_COMMAND_FAILED:fresh-native-inference:1"
                or prior or card_dir.exists() or card_dir.is_symlink()
                or os.getenv("DAILY_NATIVE_SCOPE") != "research_only"):
            raise
        log = (output / "commands/fresh-native-inference.stderr.log").read_bytes()
        receipt = d.read(output / "commands/fresh-native-inference.receipt.json")
        if receipt["returncode"] != 1 or receipt["stderr_sha256"] != sha256(log):
            raise
        retry_ids = remaining_after_kickoff(log.decode(), d.read(output / "schedule.json")["games"],
                                            expected, d.now())
        if not retry_ids or time.monotonic() >= deadline:
            raise
        # Keep the failed prefix intact. The unchanged wrapper takes a new
        # writer clock and rechecks the sources in a separate empty journal.
        successor = output / "remaining-checkpoints"
        successor.mkdir(exist_ok=False)
        retry_args = [*args[:-1], str(successor)]
        run_command("remaining-native-inference", retry_args, checkout, output, env,
                    timeout=deadline - time.monotonic())
    path = card_dir / "diagnostic_card.json"
    native = d.read(card_dir / "fresh_run_receipt.json")
    if (native.get("forecast_consumption_verified") is not True or native.get("card_sha256") != d.digest(path)
            or native.get("state_id") != state_id
            or native.get("seed_id") != seed_id or native.get("model_refitted") is not False
            or native.get("defaults_changed") is not False or native.get("action_authority") is not False
            or native.get("market_overlay_enabled") is not False):
        raise ValueError("NFL_NATIVE_CONSUMPTION_OR_AUTHORITY_UNVERIFIED")
    verify_recovered_winner_scope(d.read(path), native)
    result = d.verify_draws(path, day, "nfl", expected_model=MODEL_ID)
    actual = set(result["verified_event_ids"])
    if retry_ids is not None:
        if actual != retry_ids or result["late_event_ids"]:
            raise ValueError("NFL_REMAINING_EVENT_CENSUS")
        result["kickoff_exclusions"] = sorted(expected - retry_ids)
        result["remaining_research_only"] = True
    if actual - expected:
        raise ValueError("NFL_UNREQUESTED_FORECAST_IDENTITY")
    result["missing_pregame_ids"] = sorted(expected - actual)
    verify_runtime_origins(checkout)
    verify_checkout(checkout)
    if card_dir == retained:
        retained.rename(output / "card")
    result.update(status=d.native_status(result), card="card/diagnostic_card.json",
                  scope="NFL_REGULAR_SEASON_SELECTED_QB_REVIEWED_RECOVERY", **plan)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--resume-from", type=Path, help="Read a retained prepared stage into a fresh output")
    args = parser.parse_args()
    output = args.output.absolute()
    prior = args.resume_from.absolute() if args.resume_from else None
    distinct_stage(prior, output)
    if output.is_symlink() or not output.is_dir() or any(output.iterdir()):
        raise ValueError("NFL_EMPTY_PRECREATED_STAGE_ROOT_REQUIRED")
    started = utc_now()
    write_json(output / "controller.start.json", {"pid": os.getpid(), "parent_pid": os.getppid(),
               "process_group": os.getpgrp(), "started_at_utc": started, "memory": memory_snapshot()})
    try:
        result = execute(args.date, args.inputs, output, args.checkout.resolve(), prior)
    except Exception as exc:
        result = {"status": "BLOCKED_OR_FAILED", "reason": type(exc).__name__ + ":" + str(exc),
                  "native_forecast_count": 0, "retained_partial_outputs": True}
    result.update(schema="sports.daily_nfl_recovery.v1",
                  required_checkout_sha=CHECKOUT_SHA, reviewed_seed_id=SEED_ID,
                  required_trace_wrapper_sha256=WRAPPER_SHA256,
                  recovery_started_at_utc=started, recovery_finished_at_utc=utc_now(),
                  action_authority=False, official_units=0, qualification="NO_PICK",
                  canonical_registration=False, publication_eligibility="INELIGIBLE",
                  predictive_validation="HOLD", model_refitted=False, selected_default_changed=False)
    write_json(output / "recovery_result.json", result)
    print(json.dumps(result, indent=2), flush=True)
    return 0 if result["status"] in {"VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
