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


class PriorWeekIdentityTests(unittest.TestCase):
    def setUp(self):
        import pandas as pd
        from test_nfl_weekly_state import fixture, source, STAMP

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name)
        self.source = source
        self.cutoff = STAMP
        self.games, self.plays = fixture()
        self.seed = {"season": 2026, "completed_week": 0, "starter_adjudications": []}
        # Include the December 3 capture's week-12 NE/LAC mismatch. These are
        # reduced test rows: the player IDs, game ID and qualifying NE count
        # come from schedule 7fd447cf… and play-by-play 943e1086….
        self.event = "2026_12_NE_LAC"
        game = {"season": 2026, "week": 12, "game_id": self.event, "home_team": "LAC",
                "away_team": "NE", "away_qb_id": "00-0039851", "home_qb_id": "00-0040464"}
        self.match = pd.DataFrame([game])
        self.dropbacks = pd.DataFrame([
            {**game, "posteam": "NE" if i < 24 else "LAC", "season_type": "REG",
             "qb_dropback": 1, "qb_spike": 0, "qb_kneel": 0, "epa": 0.1,
             "passer_player_id": "00-0038476" if i < 24 else game["home_qb_id"]}
            for i in range(24 + 35)])

    def preflight(self, target):
        pbp = self.source(self.plays)
        path = self.output / "play_by_play_2026.csv"
        path.write_text(pbp["text"])
        return recovery.preflight_weekly_identities(self.output, self.source(self.games, True),
                                                    path, pbp["receipt"], self.seed, target, self.cutoff)

    def test_dec3_week12_conflict_preserves_nominal_and_observed_passers(self):
        rows = recovery.check_starter_identities(self.match, self.dropbacks, self.seed, self.cutoff)
        self.assertEqual([r["team"] for r in rows if not r["matched"]], ["NE"])
        self.assertEqual(rows[0]["schedule_starter"], "00-0039851")
        self.assertEqual(rows[0]["active_starter"], "00-0039851")
        self.assertEqual(rows[0]["qualifying_dropbacks_by_passer"], {"00-0038476": 24})

    def test_future_conflict_in_requested_chain_refuses_before_advancing_first_week(self):
        self.plays.loc[(self.plays.week == 2) & (self.plays.posteam == "DEN"), "passer_player_id"] = "other"
        with self.assertRaisesRegex(ValueError, "STARTER_DROPBACK_BINDING:2026_02_DEN_KC/DEN"):
            self.preflight(3)
        receipt = json.loads((self.output / "prior_week_identities.json").read_text())
        self.assertEqual(receipt["status"], "BLOCKED")
        self.assertEqual(len(receipt["team_sides"]), 64)

    def test_consistent_identity_admits_then_native_advance_and_replay_match(self):
        import os
        from models.nfl.contextual import base_features, weekly_state
        from models.nfl.contextual.assimilation import serialize_states
        from models.nfl.contextual.model import load_artifact
        from models.nfl.contextual.recovered_inference import digest
        from test_nfl_weekly_state import TEAMS

        identity = self.preflight(2)
        receipt = self.output / "prior_week_identities.json"
        self.assertEqual(identity, hashlib.sha256(receipt.read_bytes()).hexdigest())
        self.assertEqual(json.loads(receipt.read_bytes())["status"], "MATCHED")
        states = serialize_states({t: base_features.TeamState() for t in TEAMS})
        historical = {"schema": "nfl.reconstructed_week_start_state.v1", "season": 2026,
                      "week": 1, "states": states, "state_sha256": digest(states),
                      "base_feature_code_sha256": weekly_state.code_identity()["base_features.py"],
                      "source_receipts": [{"source": "SYNTHETIC_TEST_ONLY"}]}
        store = self.output / "state"
        schedule, pbp = self.source(self.games, True), self.source(self.plays)
        model = load_artifact(ROOT / "data/nfl/contextual_v1/model_packed.json")
        seed_id = weekly_state.initialize(store, historical, schedule, model, self.cutoff)
        with patch.dict(os.environ, {"NFL_WEEKLY_STATE_SEED_SHA256": seed_id}):
            key = weekly_state.advance(store, seed_id, seed_id, model, schedule, pbp, 1, self.cutoff)
            state = weekly_state.load_verified(store, key, model, self.cutoff, seed_id)
            self.assertEqual(state["completed_week"], 1)
            self.assertEqual(len(state["consumed_game_ids"]), 16)

    def test_conflicting_event_week_team_and_unsupported_passer_are_refused(self):
        for column, value in (("game_id", "other"), ("week", 5), ("season", 2025),
                              ("home_team", "NE"), ("season_type", "POST"), ("posteam", "BUF")):
            with self.subTest(column=column):
                plays = self.dropbacks.copy()
                plays.loc[0, column] = value
                with self.assertRaisesRegex(ValueError, "NFL_PBP_IDENTITY"):
                    recovery.check_starter_identities(self.match, plays, self.seed, self.cutoff)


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
