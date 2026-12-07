"""Read-only diagnostics and an opt-in, hosted native controller fault exercise."""
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import nfl_stage_control as control
from scripts.daily_nfl_recovery import lock_snapshot


def hashes(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


class StageControls(unittest.TestCase):
    def test_numeric_exit_code_does_not_prove_signal(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            args = [sys.executable, "-c", "raise SystemExit(137)"]
            self.assertEqual(control.supervise(args, work / "stage", work / "obs", "2026-12-06", "first"), 137)
            report = control.inspect(work / "stage", work / "obs", "2026-12-06", "first")
            self.assertFalse(report["retry"])
            self.assertIsNone(report["stage_evidence"]["signal"])
            self.assertFalse(report["stage_evidence"]["controller_sigkill"])
            self.assertEqual(report["resource_evidence"]["cause"], "UNDETERMINED_REQUIRES_CORROBORATION")

    def test_live_writer_lock_is_held_and_retry_wait_is_bounded(self):
        with TemporaryDirectory() as path:
            writer = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
            reader = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(writer, fcntl.LOCK_EX)
                with self.assertRaisesRegex(TimeoutError, "WRITER_STILL_ACTIVE"):
                    lock_snapshot(reader, timeout=0)
                fcntl.flock(writer, fcntl.LOCK_UN)
                lock_snapshot(reader, timeout=0)
            finally:
                os.close(writer)
                os.close(reader)

    def test_dmesg_permissions_and_named_oom_victims(self):
        now = control.utc_now()
        denied = {"status": "UNAVAILABLE", "reason": "Operation not permitted"}
        with patch.object(control, "command_output", side_effect=[dict(denied), {}, {}]):
            report = control.observe_failure(now, [752])
        self.assertEqual(report["kernel"], {**denied, "scope":"SINCE_STAGE_START"})
        lines = "Out of memory: Killed process 752 (python)\nKilled process 271 (other)\nnormal event\n"
        with patch.object(control, "command_output", side_effect=[{"status":"READ", "text":lines}, {}, {}]):
            report = control.observe_failure(now, [752])
        self.assertEqual(report["kernel"]["named_worker_pids"], [752])
        self.assertEqual(report["kernel"]["matching_line_count"], 2)

    @unittest.skipUnless(os.getenv("NFL_STAGE_FAULT_CHECKOUT"), "requires pinned runtime on hosted runner")
    def test_controller_sigkill_resumes_only_second_game(self):
        checkout = Path(os.environ["NFL_STAGE_FAULT_CHECKOUT"]).resolve()
        self.assertEqual(subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip(),
                         "4b6422951165834aa2216a332fc5a4849222ca20")
        with TemporaryDirectory() as temp:
            work = Path(temp)
            first, resumed, controls = (work / name for name in ("first", "resumed", "observations"))
            day = "2026-12-06"
            driver = [sys.executable, "-m", "tests.nfl_stage_fault_native"]
            # Launch the real fitter-free frozen runtime in a separate interpreter with its own imports.
            previous = Path.cwd()
            os.chdir(checkout)
            try:
                rc = control.supervise([*driver, "controller", str(first), str(first)], first, controls, day, "first")
                self.assertEqual(rc, 137)
                diag = control.inspect(first, controls, day, "first")
                self.assertTrue(diag["retry"])
                self.assertEqual(diag["stage_evidence"]["signal"], 9)
                frozen = hashes(first)
                committed = first / "inference-checkpoints/events"
                self.assertEqual([p.name for p in committed.iterdir()], ["2026_02_DEN_KC"])
                retry = [*driver, "resume", str(first), str(resumed), str(control.ROOT / "scripts/daily_nfl_recovery.py")]
                self.assertEqual(control.supervise(retry, resumed, controls, day, "retry"), 0)
                self.assertEqual(hashes(first), frozen)
                evidence = json.loads((resumed / "tested-receipts.json").read_bytes())
                self.assertEqual(evidence["duplicate_event_checkpoints"], 0)
                self.assertEqual(evidence["computed_on_resume"], ["2026_02_DET_BUF"])
                self.assertEqual([dt.datetime.fromisoformat(e["native_created_at"]).hour
                                  for e in evidence["events"].values()], [9, 10])
                self.assertTrue(evidence["repeated_readback_matches"])
                self.assertEqual(hashes(committed / "2026_02_DEN_KC"),
                                 hashes(resumed / "inference-checkpoints/events/2026_02_DEN_KC"))
                if report := os.getenv("NFL_STAGE_FAULT_REPORT"):
                    control.write_json(Path(report), {"controller":diag, "native_readback":evidence,
                        "first_stage_immutable":True, "trigger":"SYNTHETIC_CONTROLLER_SIGKILL",
                        "source_clocks":"synthetic fixed clock fixture", "research_only":True})
            finally:
                os.chdir(previous)
