"""Integrity tests for the reviewed NFL seed handoff; no synthetic sports forecasts."""
import gzip
import hashlib
import importlib.util
import json
import os
import signal
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("daily_nfl_recovery_test_module", ROOT / "scripts/daily_nfl_recovery.py")
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


def test_dec07_verifier_reads_retained_winner_without_pro_availability(tmp_path):
    from scripts import daily_card_workflow as daily

    # Original card/ and failing stage receipt from hosted run 47800696576, artifact 16050348876.
    fixture = ROOT / "tests/fixtures/dec07_nfl_verifier.zip"
    assert daily.digest(fixture) == "49e9358a7b1afd7ef8c5c8a6dbf856a1f965d73d0e4b93417fa0077ada7d29d5"
    with ZipFile(fixture) as archive:
        archive.extractall(tmp_path)
    original = daily.read(tmp_path / "stage_receipt.json")
    assert original["status"] == "BLOCKED_OR_FAILED" and "ImportError" in original["reason"]
    assert original["native_forecast_count"] == 0
    before = daily.manifest(tmp_path)
    daily.verify_manifest(tmp_path / "card")
    # The pinned NFL interpreter genuinely has models.current but no availability module.
    missing = {"models.current": types.ModuleType("models.current"), "models.current.availability": None}
    with patch.dict(sys.modules, missing):
        result = daily.verify_draws(tmp_path / "card/diagnostic_card.json", "2026-12-07", "nfl", recovery.MODEL_ID)
    assert result["card_sha256"] == "6dd273c3ab9dbd99fda4fe845e6d3d0db24e05c169fe844516bfbf24189faf05"
    assert result["verified_event_ids"] == ["2026_13_DAL_SEA"]
    assert result["retained_winner_draws_verified"] == 100000
    assert daily.manifest(tmp_path) == before


class ReviewedSeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.seed_dir = self.root / "seed"
        shutil.copytree(ROOT / "data/nfl/recovery_seed_20261122", self.seed_dir)

    def tearDown(self):
        self.temp.cleanup()

    def test_exact_native_seed_and_historical_clocks_survive_restore(self):
        store = self.root / "state"
        provenance = recovery.restore_seed(self.seed_dir, store)
        raw = (store / "objects" / (recovery.SEED_ID + ".json")).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), recovery.SEED_ID)
        self.assertEqual(len(raw), 9400354)
        self.assertEqual((store / "HEAD").read_text().strip(), recovery.SEED_ID)
        seed = json.loads(raw)
        self.assertEqual(seed["code"], recovery.CODE_PINS)
        self.assertEqual(seed["completed_week"], 0)
        self.assertTrue(seed["cutoff_utc"].startswith("2026-11-22"))
        self.assertEqual(seed["schedule_source"]["receipt"]["sha256"], provenance["seed_schedule_sha256"])
        self.assertEqual(len(seed["starter_adjudications"]), 11)
        self.assertFalse(seed["action_authority"])

    def test_week12_review_only_applies_to_the_known_schedule_error(self):
        header = "game_id,away_team,home_team,away_qb_id\n"
        stale = "2026_12_NE_LAC,NE,LAC,00-0039851\n"
        corrected = "2026_12_NE_LAC,NE,LAC,00-0038476\n"
        self.assertFalse(recovery.requires_week12_review(12, ""))
        self.assertTrue(recovery.requires_week12_review(13, header + stale))
        self.assertFalse(recovery.requires_week12_review(13, header + corrected))
        for rows, error in [(stale + stale, "EVENT"), ("", "EVENT"),
                            (stale.replace(",NE,LAC,", ",LAC,NE,"), "EVENT"),
                            (stale.replace("00-0039851", "other"), "STARTER")]:
            with self.subTest(rows=rows):
                with self.assertRaisesRegex(ValueError, "NFL_WEEK12_" + error):
                    recovery.requires_week12_review(13, header + rows)

    def test_week12_review_is_derived_from_the_original_and_independently_pinned(self):
        original = recovery.restore_seed(self.seed_dir, self.root / "original")
        result = recovery.restore_seed(self.seed_dir, self.root / "reviewed", week12_review=True)
        self.assertEqual(result["parent_seed_id"], original["seed_id"])
        self.assertEqual(result["seed_id"], recovery.WEEK12_SEED_ID)
        object_file = self.root / "reviewed/objects" / (result["seed_id"] + ".json")
        self.assertEqual(hashlib.sha256(object_file.read_bytes()).hexdigest(), result["seed_id"])
        self.assertEqual(len(json.loads(object_file.read_bytes())["starter_adjudications"]), 12)
        (self.seed_dir / "week12-adjudication.json.gz").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "REVIEW_PIN"):
            recovery.restore_seed(self.seed_dir, self.root / "bad", week12_review=True)
        self.assertFalse((self.root / "bad").exists())

    def test_archive_tamper_refuses_before_store_creation(self):
        path = self.seed_dir / "reviewed-seed.json.gz"
        raw = bytearray(path.read_bytes())
        raw[len(raw) // 2] ^= 1
        path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "ARCHIVE_PIN_MISMATCH"):
            recovery.restore_seed(self.seed_dir, self.root / "state")
        self.assertFalse((self.root / "state").exists())

    def test_altered_seed_with_matching_self_assertion_still_refuses(self):
        path = self.seed_dir / "reviewed-seed.json.gz"
        seed = json.loads(gzip.decompress(path.read_bytes()))
        seed["cutoff_utc"] = "2026-11-29T01:00:00+00:00"
        altered = json.dumps(seed, sort_keys=True, separators=(",", ":")).encode()
        path.write_bytes(gzip.compress(altered, mtime=0))
        provenance_path = self.seed_dir / "provenance.json"
        provenance = json.loads(provenance_path.read_bytes())
        provenance["seed_id"] = hashlib.sha256(altered).hexdigest()
        provenance["compressed_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        provenance_path.write_text(json.dumps(provenance))
        with self.assertRaisesRegex(ValueError, "PROVENANCE_PIN_MISMATCH"):
            recovery.restore_seed(self.seed_dir, self.root / "state")
        self.assertFalse((self.root / "state").exists())

    def test_retry_cannot_overwrite_existing_state(self):
        store = self.root / "state"
        recovery.restore_seed(self.seed_dir, store)
        before = (store / "HEAD").read_bytes()
        with self.assertRaises(FileExistsError):
            recovery.restore_seed(self.seed_dir, store)
        self.assertEqual((store / "HEAD").read_bytes(), before)

    def test_symlink_seed_is_refused(self):
        path = self.seed_dir / "reviewed-seed.json.gz"
        target = self.root / "elsewhere.gz"
        path.rename(target)
        path.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "SEED_FILES_REQUIRED"):
            recovery.verified_seed(self.seed_dir)


class RuntimeBindingTests(unittest.TestCase):
    def test_copied_trace_verifier_preserves_reviewed_bytes(self):
        raw = recovery.verified_wrapper(ROOT / "scripts/daily_nfl_verified_inference.py")
        self.assertEqual(hashlib.sha256(raw).hexdigest(), recovery.WRAPPER_SHA256)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "wrapper.py"
            path.write_bytes(raw.replace(b"INFERENCE_TRACE_CARD_MISMATCH", b"BYPASSED_TRACE_MISMATCH"))
            with self.assertRaisesRegex(ValueError, "TRACE_WRAPPER_PIN_MISMATCH"):
                recovery.verified_wrapper(path)

    def test_import_from_other_checkout_is_refused(self):
        fake = types.ModuleType("models.nfl.forbidden_test")
        fake.__file__ = "/different-checkout/models/nfl/forbidden_test.py"
        with patch.dict(sys.modules, {"models.nfl.forbidden_test": fake}):
            with self.assertRaisesRegex(ValueError, "MIXED_RUNTIME_IMPORT"):
                recovery.verify_runtime_origins(Path("/pinned-checkout"))

    def test_wrong_git_head_refuses_before_model_access(self):
        with patch.object(recovery.subprocess, "check_output", return_value="f" * 40 + "\n"):
            with self.assertRaisesRegex(ValueError, "CHECKOUT_PIN_MISMATCH"):
                recovery.verify_checkout(Path("/tmp"))

    def test_dirty_native_checkout_refuses(self):
        with patch.object(recovery.subprocess, "check_output",
                          side_effect=[recovery.CHECKOUT_SHA + "\n", " M models/nfl/contextual/runtime.py\n"]):
            with self.assertRaisesRegex(ValueError, "NATIVE_CHECKOUT_MODIFIED"):
                recovery.verify_checkout(Path("/tmp"))


class RecoveryCheckpointTests(unittest.TestCase):
    def test_snapshot_copies_commits_and_leaves_staging_in_the_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            prior, fresh = Path(tmp) / 'prior', Path(tmp) / 'fresh'
            fresh.mkdir()
            for name in ('pending-event/partial', 'session/header', 'events/game/draw'):
                path = prior / 'inference-checkpoints' / name
                path.parent.mkdir(parents=True)
                path.write_text(name)
            recovery.copy_resume_snapshot(prior, fresh)
            files = {str(p.relative_to(fresh)) for p in fresh.rglob('*') if p.is_file()}
            self.assertEqual(files, {'inference-checkpoints/session/header', 'inference-checkpoints/events/game/draw'})
            self.assertTrue((prior / 'inference-checkpoints/pending-event/partial').is_file())

    def test_snapshot_preserves_sealed_card_for_worker_reverification(self):
        with tempfile.TemporaryDirectory() as tmp:
            prior, fresh = Path(tmp) / 'prior', Path(tmp) / 'fresh'
            fresh.mkdir()
            journal = prior / 'inference-checkpoints'
            (journal / 'session').mkdir(parents=True)
            sealed = journal / 'assemblies-test/pending-test/card'
            sealed.mkdir(parents=True)
            (sealed / 'diagnostic_card.json').write_bytes(b'frozen')
            (sealed / 'manifest.json').write_bytes(b'{}')
            recovery.copy_resume_snapshot(prior, fresh)
            self.assertEqual((fresh / 'retained-card/diagnostic_card.json').read_bytes(), b'frozen')
            self.assertFalse((fresh / 'card').exists())
            self.assertEqual((sealed / 'diagnostic_card.json').read_bytes(), b'frozen')

    def test_verified_legacy_card_and_overlapping_outputs_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            prior, fresh = Path(tmp) / 'prior', Path(tmp) / 'fresh'
            fresh.mkdir()
            recovery.write_json(prior / 'card/fresh_run_receipt.json', {'forecast_consumption_verified': True})
            with self.assertRaisesRegex(ValueError, 'LEGACY_CARD_ALREADY_VERIFIED'):
                recovery.copy_resume_snapshot(prior, fresh)
            for path in (prior, prior / 'new', prior.parent):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'DISTINCT_RESUME_STAGE'):
                    recovery.distinct_stage(prior, path)
            self.assertEqual(list(fresh.iterdir()), [])

    def test_signal_timeout_and_regular_failure_have_distinct_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for label, code, timeout, error, rc, failure in (
                    ('signalled', 'import os, signal; os.kill(os.getpid(), signal.SIGKILL)',
                     10, recovery.InferenceInterrupted, -signal.SIGKILL, 'NATIVE_COMMAND_SIGNAL'),
                    ('deadline', 'import time; time.sleep(30)',
                     0.15, recovery.InferenceInterrupted, None, 'NATIVE_COMMAND_TIMEOUT'),
                    ('refused', 'raise SystemExit(2)', 10, RuntimeError, 2, None)):
                with self.subTest(label=label), self.assertRaises(error) as caught:
                    recovery.run_command(label, [sys.executable, '-c', code], root, root, os.environ, timeout)
                self.assertIs(type(caught.exception), error)
                receipt = json.loads((root / 'commands' / (label + '.receipt.json')).read_text())
                self.assertEqual(receipt['returncode'], rc)
                self.assertEqual(receipt.get('failure'), failure)
                self.assertEqual(receipt['timeout_seconds'], timeout)
                self.assertGreater(receipt['elapsed_seconds'], 0)

    def test_start_evidence_survives_worker_kill_and_oom_counter_is_scoped(self):
        import signal
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for label, samples, delta in (
                    ("counters", [{"cgroup": "/job", "oom_kill": 2}, {"cgroup": "/job", "oom_kill": 3}], 1),
                    ("no_counters", [None, None], None)):
                with self.subTest(label=label), patch.object(recovery, "memory_snapshot", side_effect=samples):
                    # Require a durable start record to exist inside the child before the injected kill.
                    program = ("from pathlib import Path; import os,signal; "
                               f"assert Path('commands/{label}.start.json').is_file(); "
                               "os.kill(os.getpid(),signal.SIGKILL)")
                    with self.assertRaises(recovery.InferenceInterrupted):
                        recovery.run_command(label, [sys.executable, "-c", program], root, root, os.environ)
                    end = json.loads((root / "commands" / (label + ".receipt.json")).read_text())
                    self.assertEqual(end["signal"], signal.SIGKILL)
                    self.assertEqual(end["cgroup_oom_kill_delta"], delta)

    def test_retry_is_bounded_and_preserves_original_deadline(self):
        interrupted = recovery.InferenceInterrupted('signal')
        with patch.object(recovery.time, 'monotonic', side_effect=[100, 140]), \
                patch.object(recovery, 'run_command', side_effect=[interrupted, interrupted]) as command:
            with self.assertRaises(recovery.InferenceInterrupted):
                recovery.run_inference([], '.', '.', {}, 90)
            self.assertEqual([c.kwargs['timeout'] for c in command.call_args_list], [90, 50])
            self.assertEqual([c.args[0] for c in command.call_args_list], ['fresh-native-inference', 'resume-native-inference'])
        with patch.object(recovery.time, 'monotonic', side_effect=[100, 191]), \
                patch.object(recovery, 'run_command', side_effect=interrupted) as command:
            with self.assertRaises(recovery.InferenceInterrupted):
                recovery.run_inference([], '.', '.', {}, 90)
            self.assertEqual(command.call_count, 1)
        with patch.object(recovery, 'run_command', side_effect=RuntimeError('identity conflict')) as command:
            with self.assertRaisesRegex(RuntimeError, 'identity conflict'):
                recovery.run_inference([], '.', '.', {}, 90)
            self.assertEqual(command.call_count, 1)


if __name__ == "__main__":
    unittest.main()
