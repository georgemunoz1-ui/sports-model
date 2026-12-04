"""Offline regression tests for the new workflow glue, not model qualification."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

from scripts import daily_card_workflow as d
from scripts import daily_product_source as product_source

TEST_SOURCE_SHA = "a" * 40


def source_metadata(*artifact_names):
    """Synthetic stand-in only for authenticated Actions metadata I/O."""
    return {"run_id": "1", "attempt": "1", "source_commit": TEST_SOURCE_SHA,
            "run": {"id": 1, "run_attempt": 1, "head_sha": TEST_SOURCE_SHA,
                    "repository": {"full_name": "georgemunoz1-ui/sports-model"},
                    "path": ".github/workflows/daily-card.yml"},
            "artifacts": [{"id": i + 1, "name": name, "digest": "sha256:" + "b" * 64,
                           "expired": False,
                           "workflow_run": {"id": 1, "head_sha": TEST_SOURCE_SHA}}
                          for i, name in enumerate(artifact_names)]}


class WorkflowContracts(unittest.TestCase):
    def test_current_pacific_date(self):
        clock = dt.datetime(2026, 11, 29, 3, tzinfo=dt.timezone.utc)
        self.assertEqual(d.validate_date("2026-11-28", clock).isoformat(), "2026-11-28")
        for value in ("2026-11-29", "2026-11-27", "20261128", "../../escape", "today"):
            with self.assertRaises(ValueError):
                d.validate_date(value, clock)

    def test_scheduled_request_uses_actual_pacific_date(self):
        clock = dt.datetime(2026, 11, 29, 3, tzinfo=dt.timezone.utc)
        self.assertEqual(d.resolve_request_date("", "schedule", clock).isoformat(), "2026-11-28")
        self.assertEqual(d.resolve_request_date("", "pull_request", clock).isoformat(), "2026-11-28")
        with self.assertRaises(ValueError):
            d.resolve_request_date("", "workflow_dispatch", clock)
        with self.assertRaises(ValueError):
            d.resolve_request_date("2026-11-29", "schedule", clock)

    def test_review_request_is_single_date_and_request_only(self):
        clock = dt.datetime(2026, 11, 29, 12, tzinfo=dt.timezone.utc)
        parent, child = "a" * 40, "b" * 40
        payload = {"schema": "sports.daily_review_request.v1", "date": "2026-11-29",
                   "requested_parent_sha": parent, "mode": "diagnostic_shadow",
                   "request_id": "owner-requested-2026-11-29-native-recovery"}
        args = dict(before=parent, after=child, ref=d.REVIEW_REQUEST_REF,
                    head=child, parents=[parent], changes=["A\t" + d.REVIEW_REQUEST_PATH],
                    attempt="1", clock=clock)
        self.assertEqual(d.validate_review_request(payload, **args), "2026-11-29")
        for override in ({"changes": args["changes"] + ["M\tscripts/generate_card_force.py"]},
                         {"changes": ["M\t" + d.REVIEW_REQUEST_PATH]},
                         {"attempt": "2"}, {"ref": "refs/heads/main"},
                         {"parents": ["c" * 40]}, {"head": "c" * 40},
                         {"clock": clock + dt.timedelta(days=1)}):
            with self.assertRaises(ValueError):
                d.validate_review_request(payload, **{**args, **override})
        for change in ({"mode": "official"}, {"requested_parent_sha": "c" * 40},
                       {"date": "2026-11-30"}, {"extra": True}):
            with self.assertRaises(ValueError):
                d.validate_review_request({**payload, **change}, **args)

    def test_review_request_requires_exact_green_parent_checks(self):
        parent = "a" * 40
        runs = [{"name": name, "event": event, "head_sha": parent, "id": i + 1,
                 "status": "completed", "conclusion": "success"}
                for i, (name, event) in enumerate(d.REVIEW_CHECKS.items())]
        self.assertEqual(set(d.verify_review_parent_checks(runs, parent)), set(d.REVIEW_CHECKS))
        for bad in (runs[:-1], [dict(r, head_sha="b" * 40) for r in runs],
                    runs + [dict(runs[0], id=100, status="in_progress", conclusion=None)],
                    runs + [dict(runs[0], id=100, conclusion="failure")]):
            with self.assertRaises(ValueError):
                d.verify_review_parent_checks(bad, parent)

    def test_manifest_detects_tamper_and_extra(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "source").write_bytes(b"original")
            d.write(root / "manifest.json", d.manifest(root))
            d.verify_manifest(root)
            (root / "source").write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                d.verify_manifest(root)
            (root / "source").write_bytes(b"original")
            (root / "extra").write_bytes(b"x")
            with self.assertRaises(ValueError):
                d.verify_manifest(root)

    def test_capture_exclusive_directory_and_artifact_root(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "artifact"
            output.mkdir()
            def fake(script, flag, dest):
                self.assertEqual(flag, "--output")
                self.assertFalse(dest.exists())
                dest.mkdir()
                d.write(dest / "report.json", {"date": "2026-11-28", "sources": [], "action_authority": False})
                d.write(dest / "manifest.json", d.manifest(dest))
            with patch.object(d, "run", fake):
                for kind in ("operational", "recovery"):
                    self.assertEqual(d.acquire(kind, "2026-11-28", output)["status"], "ACQUIRED")
            self.assertTrue((output / "2026-11-28/operational/manifest.json").is_file())
            self.assertTrue((output / "2026-11-28/recovery/manifest.json").is_file())

    def test_nhl_scope_from_adjacent_raw(self):
        from scripts.nhl_history_applicability import SCOPE_SHA256
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            op = root / "op"
            op.mkdir()
            stamp = "2026-11-28T12:00:00+00:00"
            receipts = []
            for date in ("20261127", "20261128", "20261129"):
                raw = json.dumps({"events": []}, sort_keys=True).encode()
                h = hashlib.sha256(raw).hexdigest()
                path = op / "raw" / (h + ".json")
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(raw)
                receipts.append({"league": "nhl", "kind": "schedule",
                    "url": "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard?dates=" + date + "&limit=1000",
                    "status": "CAPTURED", "http_status": 200, "raw_path": str(path.relative_to(op)),
                    "raw_sha256": h, "requested_at_utc": stamp, "retrieved_at_utc": stamp})
            d.write(op / "report.json", {"date": "2026-11-28", "timezone": d.PACIFIC.key,
                                        "action_authority": False, "sources": receipts})
            d.write(op / "manifest.json", d.manifest(op))
            dest = root / "current"
            cutoff = d.instant(stamp)
            d.make_nhl_current(op, "2026-11-28", dest, cutoff)
            d.verify_manifest(dest)
            self.assertEqual(d.read(dest / "report.json")["season_scope_sha256"], SCOPE_SHA256)
            self.assertEqual(d.read(dest / "events.json"), {"nhl": {}})
            self.assertEqual(d.read(dest / "report.json")["covered_dates"], ["2026-11-28"])
            with self.assertRaises(ValueError):
                d.captured_schedule(op, "nba", "2026-11-28", cutoff)

    def test_nhl_lock_preserved_in_native_and_transport_manifests(self):
        from scripts import nhl_atomic_capture as atomic
        from shutil import copytree, ignore_patterns
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stage = root / "stage"
            stage.mkdir()
            history = stage / "history"

            def fake(script, *args):
                self.assertEqual(script, "capture_team_histories")
                self.assertEqual(args[-1], history)
                history.mkdir()
                (history / ".collector.lock").touch()
                (history / "evidence.json").write_bytes(b"source bytes")
                (history / "dependency.lock").write_bytes(b"retain")
                atomic.manifest(history)
                self.assertIn(".collector.lock", d.read(history / "manifest.json"))

            with patch.object(d, "run", fake):
                d.capture_nhl_history(history)
            self.assertEqual((history / ".collector.lock").read_bytes(), b"")
            native_manifest = (history / "manifest.json").read_bytes()
            d.verify_manifest(history)
            d.write(stage / "stage_manifest.json", d.manifest(stage, "stage_manifest.json"))
            d.verify_nhl_transport(stage)
            self.assertIn("history/.collector.lock", d.read(stage / "stage_manifest.json"))
            self.assertIn("history/dependency.lock", d.read(stage / "stage_manifest.json"))
            restored = root / "restored"
            copytree(stage, restored)
            d.verify_nhl_transport(restored)
            d.verify_manifest(restored / "history")
            self.assertEqual((restored / "history/manifest.json").read_bytes(), native_manifest)
            incomplete = root / "incomplete"
            copytree(stage, incomplete, ignore=ignore_patterns(".*"))
            with self.assertRaises(ValueError):
                d.verify_nhl_transport(incomplete)
            (restored / "history/evidence.json").unlink()
            with self.assertRaises(ValueError):
                d.verify_nhl_transport(restored)

    def test_nhl_failed_capture_preserves_receipts_and_lock(self):
        from scripts import nhl_atomic_capture as atomic
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history = root / "history"

            def fail(script, *args):
                history.mkdir()
                (history / ".collector.lock").touch()
                (history / "report.json").write_bytes(b'{"status":"INCOMPLETE"}')
                atomic.manifest(history)
                raise RuntimeError("capture_team_histories:EXIT_2")

            with patch.object(d, "run", fail):
                with self.assertRaisesRegex(RuntimeError, "EXIT_2"):
                    d.capture_nhl_history(history)
            self.assertEqual((history / ".collector.lock").read_bytes(), b"")
            self.assertTrue((history / "report.json").exists())
            d.verify_manifest(history)
            d.write(root / "stage_manifest.json", d.manifest(root, "stage_manifest.json"))
            d.verify_nhl_transport(root)

    def test_nhl_transport_refuses_nonempty_lock_and_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history = root / "history"
            history.mkdir()
            lock = history / ".collector.lock"
            lock.write_bytes(b"unexpected")
            with self.assertRaisesRegex(ValueError, "UNEXPECTED_NHL_COLLECTOR_LOCK"):
                d.verify_nhl_transport(root)
            lock.unlink()
            (root / "ordinary").write_bytes(b"source")
            lock.symlink_to(root / "ordinary")
            with self.assertRaisesRegex(ValueError, "NHL_TRANSPORT_SYMLINK_REFUSED"):
                d.verify_nhl_transport(root)

    def test_unexpected_hidden_evidence_is_not_silently_excluded(self):
        from shutil import copytree, ignore_patterns
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stage = root / "stage"
            stage.mkdir()
            (stage / ".evidence.json").write_bytes(b"must not disappear")
            (stage / "visible.json").write_bytes(b"source")
            d.write(stage / "stage_manifest.json", d.manifest(stage, "stage_manifest.json"))
            self.assertIn(".evidence.json", d.read(stage / "stage_manifest.json"))
            with self.assertRaisesRegex(ValueError, "NHL_TRANSPORT_UNEXPECTED_HIDDEN_PATH"):
                d.verify_nhl_transport(stage)
            restored = root / "restored"
            copytree(stage, restored, ignore=ignore_patterns(".*"))
            with self.assertRaises(ValueError):
                d.verify_manifest(restored, "stage_manifest.json")

    def test_nfl_missing_source_is_not_no_games(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises((OSError, ValueError)):
                d.nfl_schedule(root, "2026-11-28")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(ValueError, "BLOCKED_NFL_STATE"):
                    d.restore_state(root, "", "")

    def test_nfl_recovery_boundary_refuses_conflicting_identity_or_status(self):
        from scripts.daily_nfl_recovery import CHECKOUT_SHA, SEED_ID, WRAPPER_SHA256
        base = {"schema": "sports.daily_nfl_recovery.v1", "required_checkout_sha": CHECKOUT_SHA,
                "reviewed_seed_id": SEED_ID, "required_trace_wrapper_sha256": WRAPPER_SHA256,
                "action_authority": False, "official_units": 0, "model_refitted": False,
                "selected_default_changed": False, "status": "BLOCKED_OR_FAILED"}
        for changes, code, expected in (({}, 2, None), ({"reviewed_seed_id": "0" * 64}, 2, "IDENTITY"),
                ({"action_authority": True}, 2, "IDENTITY"), ({}, 0, "EXIT_STATUS"),
                ({"status": "VERIFIED_NATIVE_OUTPUT"}, 2, "EXIT_STATUS"),
                ({"card": "card/diagnostic_card.json"}, 2, "BLOCKED_CARD_LINK")):
            with self.subTest(changes=changes, code=code), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                d.write(root / "recovery_result.json", {**base, **changes})
                with patch.object(d, "run", return_value=code):
                    if expected:
                        with self.assertRaisesRegex(ValueError, expected):
                            d.nfl_recovery("2026-11-29", root, root, root)
                    else:
                        result = d.nfl_recovery("2026-11-29", root, root, root)
                        self.assertEqual(result["status"], "BLOCKED_OR_FAILED")
                        self.assertEqual(result["recovery_schema"], base["schema"])
                        self.assertNotIn("schema", result)
                        self.assertNotIn("card", result)

    def test_nfl_recovery_cli_routes_explicit_inputs_and_checkout(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = ["daily_card_workflow.py", "nfl-recovery", "--date", "2026-11-29",
                    "--inputs", str(root / "inputs"), "--output", str(root / "output"),
                    "--checkout", str(root / "checkout")]
            with patch.object(sys, "argv", args), patch.object(d, "nfl_recovery", return_value=0) as native, \
                 patch.object(d, "stage", side_effect=lambda out, day, label, fn: fn(out)):
                self.assertEqual(d.main(), 0)
            native.assert_called_once_with("2026-11-29", root / "inputs", root / "output", root / "checkout")

    def test_cfb_cli_preserves_separate_raw_artifact_roots(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = ["daily_card_workflow.py", "shared", "--league", "cfb", "--date", "2026-11-29",
                    "--inputs", str(root / "recovery-date"), "--output", str(root / "output"),
                    "--operational-inputs", str(root / "operational-date")]
            with patch.object(sys, "argv", args), patch.object(d, "shared", return_value=0) as native, \
                 patch.object(d, "stage", side_effect=lambda out, day, label, fn: fn(out)):
                self.assertEqual(d.main(), 0)
            native.assert_called_once_with("cfb", "2026-11-29", root / "recovery-date", root / "output",
                                           root / "operational-date")

    def test_partial_native_exit_keeps_verified_rows_and_refuses_invalid_draws(self):
        import numpy as np
        day = "2026-11-29"
        clock = d.instant("2026-11-29T11:00:00Z")
        for native_rc, invalid_probability in ((2, False), (2, True), (1, False)):
            with self.subTest(native_rc=native_rc, invalid_probability=invalid_probability), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                inputs = root / "inputs"
                recovery = root / "sources/recovery"
                recovery.mkdir(parents=True)
                d.write(recovery / "report.json", {"synthetic_fixture": True})
                d.write(recovery / "manifest.json", d.manifest(recovery))
                output = inputs / f"evidence-cfb-{day}-1-1"

                def native(command, **kwargs):
                    script = Path(command[1]).stem
                    if script == "prepare_cfb_current":
                        d.write(output / "packages/cfb/package.json", {"model_id": "synthetic.cfb.v1"})
                        return subprocess.CompletedProcess(command, 0)
                    if script == "review_frozen_card":
                        from scripts.review_frozen_card import write_review
                        write_review(d.read(Path(command[2])), Path(command[3]))
                        return subprocess.CompletedProcess(command, 0)
                    self.assertEqual(script, "generate_card_force")
                    card_dir = output / "card"
                    draws = card_dir / "draws/test_cfb_event.semantic-v2"
                    draws.mkdir(parents=True)
                    winner = np.zeros(d.DRAWS, dtype=np.uint8)
                    winner[:75000] = 1
                    np.save(draws / "winner_draws.npy", winner)
                    d.write(draws / "manifest.json", d.manifest(draws))
                    d.write(card_dir / "diagnostic_card.json", {
                        "card_date": day, "league": "cfb", "actionable": False,
                        "authority": "SHADOW_ONLY", "simulation_count": d.DRAWS,
                        "pit_provenance": {"pit_status": "TEST_ONLY", "source_attestation": {
                            "status": "RAW_BYTES_AND_RECEIPTS_VERIFIED"}},
                        "as_of_utc": clock.isoformat(), "generated_at_utc": clock.isoformat(),
                        "forecast_count": 1, "scheduled_game_count": 2, "incidents": [],
                        "coverage_breach_event_ids": [], "forecasts": [{
                            "event_id": "test:cfb:event", "forecast_status": "FORECAST_GENERATED",
                            "action_authority": False, "dose": 0, "model_id": "synthetic.cfb.v1",
                            "input_snapshot_hash": "test-input", "model_state_config_hash": "test-state",
                            "simulation": {"draw_directory": str(draws)}, "home_team": "TEST_HOME",
                            "away_team": "TEST_AWAY", "model_winner": "TEST_HOME", "model_p": .75,
                            "sim_p": .74 if invalid_probability else .75,
                            "identity_semantics": "market_blind_numeric.v2",
                            "start_time_utc": "2026-11-29T20:00:00Z"}]})
                    return subprocess.CompletedProcess(command, native_rc)

                with patch.object(d, "now", return_value=clock), \
                     patch.object(d.subprocess, "run", side_effect=native), \
                     patch.object(d.subprocess, "check_output", return_value=TEST_SOURCE_SHA + "\n"), \
                     patch.object(product_source, "resolve_producer_metadata", return_value=source_metadata(output.name)), \
                     patch.object(product_source, "verify_artifact_archive", side_effect=lambda artifact, folder, daily: artifact["digest"]), \
                     patch.dict(os.environ, {"GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
                         "VALIDATED_ATTEMPT": "1", "RUN_MANIFEST_MODE": "diagnostic", "JOB_RESULTS": "{}", "DOWNLOAD_OUTCOME": "success"}):
                    self.assertEqual(d.stage(output, day, "cfb", lambda dest: d.shared("cfb", day, root / "sources", dest)), 2)
                    receipt = d.read(output / "stage_receipt.json")
                    self.assertEqual(d.finalize(day, inputs, root / "aggregate"), 2)
                    board = d.read(root / "aggregate/board.json")
                if native_rc == 2 and not invalid_probability:
                    self.assertEqual(receipt["status"], "PARTIAL_NATIVE_OUTPUT")
                    self.assertEqual(receipt["native_exit_code"], 2)
                    self.assertEqual(receipt["verified_event_ids"], ["test:cfb:event"])
                    self.assertEqual(len(board), 1)
                    self.assertTrue(board[0]["verified_pregame"])
                    self.assertEqual(board[0]["simulated_winner_probability"], .75)
                    products = d.read(root / "aggregate/products.json")
                    typed_manifest = d.read(root / "aggregate/product_manifest.json")
                    self.assertEqual(products["metrics"]["numeric_winner_count"], 1)
                    self.assertEqual(products["metrics"]["native_spread_count"], 0)
                    self.assertNotEqual(products["metrics"]["card_status"], "COMPLETE")
                    self.assertEqual(len(products["coverage"]), 2)
                    self.assertTrue(all(row["forecast_status"] == "NOT_EXECUTED" for row in products["coverage"]))
                    self.assertEqual(typed_manifest["execution_run_id"], "1")
                    self.assertEqual(typed_manifest["source_commit"], TEST_SOURCE_SHA)
                    self.assertEqual(typed_manifest["admitted_count"], 3)
                    d.verify_manifest(root / "aggregate")
                else:
                    self.assertEqual(receipt["status"], "BLOCKED_OR_FAILED")
                    self.assertNotIn("card", receipt)
                    self.assertEqual(board, [])
                    self.assertIn("DRAW_PROBABILITY_MISMATCH" if invalid_probability else "EXIT_1", receipt["reason"])

    def test_finalize_missing_artifacts_refuses_publishable_edition(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.dict(os.environ, {"GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
                                        "JOB_RESULTS": "{}", "DOWNLOAD_OUTCOME": "failure"}), \
                 patch.object(product_source, "resolve_producer_metadata", return_value=source_metadata()):
                self.assertEqual(d.finalize("2026-11-28", root / "missing", root / "final"), 2)
            failure = d.read(root / "final.failure.json")
            self.assertEqual(failure["disposition"], "NO_ELIGIBLE_RUN")
            self.assertFalse(failure["manifest_published"])
            self.assertEqual(failure["action_authority"], "OFF")
            self.assertFalse((root / "final").exists())
            self.assertTrue((root / "final.failed").is_dir())
            self.assertEqual(sum(r["status"] == "MISSING_OR_INVALID_ARTIFACT"
                                 for r in failure["stage_results"].values()), 10)

    def test_finalize_nhl_transport_refusal_is_not_forecast(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inputs = root / "inputs"
            stage = inputs / "evidence-nhl-2026-11-29-1-1"
            stage.mkdir(parents=True)
            d.write(stage / "transport_gate.json", {
                "schema": "sports.nhl_transport_gate.v1", "status": "TRANSPORT_REFUSED",
                "date": "2026-11-29", "run_id": "1", "run_attempt": "1",
                "action_authority": False, "reason": "NHL_TRANSPORT_UNEXPECTED_HIDDEN_PATH",
            })
            with patch.dict(os.environ, {"GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
                                        "JOB_RESULTS": "{}", "DOWNLOAD_OUTCOME": "success"}), \
                 patch.object(product_source, "resolve_producer_metadata", return_value=source_metadata(stage.name)), \
                 patch.object(product_source, "verify_artifact_archive", side_effect=lambda artifact, folder, daily: artifact["digest"]):
                self.assertEqual(d.finalize("2026-11-29", inputs, root / "final"), 2)
            report = d.read(root / "final/report.json")
            self.assertEqual(report["stage_results"]["nhl"]["status"], "TRANSPORT_REFUSED")
            self.assertEqual(report["board_rows"], 0)
            self.assertEqual(report["status"], "PARTIAL_OR_BLOCKED")
            manifest = d.read(root / "final/product_manifest.json")
            self.assertEqual(manifest["admitted_count"], 0)
            self.assertNotEqual(manifest["metrics"]["card_status"], "COMPLETE")
            d.verify_manifest(root / "final")

    def test_workflow_shell_and_paths(self):
        wf = yaml.load((d.ROOT / ".github/workflows/daily-card.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertIn("workflow_dispatch", wf["on"])
        self.assertEqual(wf["on"]["schedule"][0]["cron"], "17 12 * * *")
        self.assertNotIn("push", wf["on"])
        self.assertEqual(wf["jobs"]["validate"]["if"],
                         "${{ github.event_name == 'workflow_dispatch' || github.event_name == 'schedule' }}")
        self.assertEqual(wf["jobs"]["checks"]["steps"][0]["with"]["fetch-depth"], "0")
        self.assertEqual(wf["permissions"], {"contents": "read"})
        for job in wf["jobs"].values():
            for step in job["steps"]:
                if "run" in step:
                    self.assertNotIn("$" + "{{", step["run"])
                    subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
        self.assertEqual(wf["jobs"]["cbb_card"]["needs"], "validate")
        cbb_checkout = next(s for s in wf["jobs"]["cbb_card"]["steps"]
                            if s.get("uses") == "actions/checkout@v4" and s.get("with", {}).get("path") == "cbb-research")
        self.assertEqual(cbb_checkout["with"]["ref"], d.CBB_COMMIT)
        cbb_checks = next(s for s in wf["jobs"]["checks"]["steps"]
                         if s.get("name") == "Checkout reviewed CBB identity successor")
        self.assertEqual(cbb_checks["with"]["ref"], d.CBB_COMMIT)
        cfb = wf["jobs"]["cfb_card"]
        self.assertEqual(cfb["needs"], ["validate", "recovery", "operational"])
        cfb_paths = [s["with"]["path"] for s in cfb["steps"] if s.get("uses") == "actions/download-artifact@v4"]
        self.assertEqual(cfb_paths, ["inputs-recovery", "inputs-operational"])
        self.assertEqual(wf["jobs"]["basketball_hockey"]["strategy"]["fail-fast"], "false")
        register = wf["jobs"]["register"]
        self.assertEqual(register["permissions"], {"contents": "write", "actions": "read"})
        self.assertEqual(register["concurrency"]["group"], "mlb-calibration-state-${{ github.ref }}")
        self.assertIn("github.event.repository.default_branch", register["if"])
        self.assertIn("github.event_name == 'schedule'", register["if"])
        self.assertEqual(register["needs"], ["validate", "cfb_card", "basketball_hockey", "nfl_card"])
        nhl_steps = wf["jobs"]["basketball_hockey"]["steps"]
        guard = next(s for s in nhl_steps if s.get("id") == "nhl_transport")
        self.assertIn("matrix.league == 'nhl'", guard["if"])
        upload = next(s for s in nhl_steps if s.get("uses") == "actions/upload-artifact@v4")
        self.assertIn("steps.nhl_transport.outcome == 'success'", upload["if"])
        self.assertIn("matrix.league == 'nhl'", upload["with"]["include-hidden-files"])
        refusal = next(s for s in nhl_steps if s.get("name") == "Retain NHL transport refusal only")
        self.assertIn("steps.nhl_transport.outcome != 'success'", refusal["if"])
        self.assertEqual(refusal["with"]["path"], "transport_gate.json")
        downloads = [s for s in wf["jobs"]["finalize"]["steps"] if s.get("uses") == "actions/download-artifact@v4"]
        self.assertEqual(len(downloads), 1)
        self.assertNotIn("name", downloads[0]["with"])
        self.assertEqual(downloads[0]["with"]["merge-multiple"], "false")


if __name__ == "__main__":
    unittest.main()
