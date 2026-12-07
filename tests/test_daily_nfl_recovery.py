"""Integrity tests for the reviewed NFL seed handoff; no synthetic sports forecasts."""
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("daily_nfl_recovery_test_module", ROOT / "scripts/daily_nfl_recovery.py")
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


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


if __name__ == "__main__":
    unittest.main()
