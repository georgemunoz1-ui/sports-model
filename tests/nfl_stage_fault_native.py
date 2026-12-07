"""Pinned-runtime side of the hosted controller SIGKILL exercise."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from unittest.mock import patch

from tests.test_nfl_inference_resume import FIRST, SECOND, execute, make_slate, read, runtime


def inputs(first):
    info = read(first / "state_binding.json")
    return first / "state", info["state_id"], info["seed_id"], [first / "sources"]


def run(role, first, destination, snapshotter=None):
    if role == "controller":
        first.mkdir()
        _, state, seed, _ = make_slate(first)
        (first / "state_binding.json").write_text(json.dumps({"state_id": state, "seed_id": seed}))
        subprocess.run([sys.executable, "-m", "tests.nfl_stage_fault_native", "worker",
                        str(first), str(first)], check=True)
        raise AssertionError("injected controller kill never happened")
    if role == "worker":
        original = runtime.persist_run

        def inject(path, result, *args):
            original(path, result, *args)
            if result["event"]["event_id"] == SECOND:
                # The worker is still alive when the stage controller is killed.
                # Stage supervision must clear this owned process group and its file lock.
                os.kill(os.getppid(), signal.SIGKILL)
                signal.pause()

        with patch.object(runtime, "persist_run", inject):
            execute(inputs(first), first / "card", first / "inference-checkpoints")
        raise AssertionError("expected worker termination")
    if role != "resume":
        raise ValueError(role)
    destination.mkdir()
    spec = importlib.util.spec_from_file_location("stage_recovery", snapshotter)
    recovery = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recovery)
    recovery.copy_resume_snapshot(first, destination)
    completed = []
    persist = runtime.persist_run

    def track(path, result, *args):
        completed.append(result["event"]["event_id"])
        return persist(path, result, *args)

    with patch.object(runtime, "persist_run", track):
        receipt = execute(inputs(first), destination / "card", destination / "inference-checkpoints", hour=10)
        second = execute(inputs(first), destination / "card", destination / "inference-checkpoints", hour=11)
    assert second == receipt and completed == [SECOND]
    observations = {}
    for event in (FIRST, SECOND):
        profile = destination / "card/draws" / event
        committed = read(profile / "registration.jsonl")
        observations[event] = {"native_created_at": committed["created_at_utc"],
                               "draw_digest": read(profile / "manifest.json")["winner_draws.npy"],
                               "product": "home_win_binary"}
    (destination / "tested-receipts.json").write_text(json.dumps({
        "events": observations, "computed_on_resume": completed, "duplicate_grades_or_registrations_claimed": False,
        "duplicate_event_checkpoints": len(receipt["inference_traces"]) - len(observations),
        "repeated_readback_matches": second == receipt, "card_sha256": receipt["card_sha256"]}))


if __name__ == "__main__":
    run(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), *sys.argv[4:])
