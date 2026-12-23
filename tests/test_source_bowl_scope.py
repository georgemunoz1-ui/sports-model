"""A bowl veto is a typed blocked stage. It can never become an empty or successful card."""
import datetime as dt
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from scripts import daily_card_workflow as daily
from scripts import prepare_cfb_current as producer
from scripts import source_bowl_scope as bowl

DAY = "2026-12-22"
NOW = daily.instant("2026-12-23T04:04:00Z")
CONTEXT = dict(GITHUB_RUN_ID="334", GITHUB_RUN_ATTEMPT="1", VALIDATED_ATTEMPT="1", GITHUB_SHA="a"*40)


def fixture(eid, start, **changes):
    row = dict(game_id=eid, season=2026, week=1, season_type="postseason",
               start_date=start, start_time_tbd=False, completed=False,
               home_id=100+eid, away_id=200+eid, home_team="Home", away_team="Away",
               home_division="fbs", away_division="fbs", home_points=None, away_points=None)
    return {**row, **changes}


class BowlScopeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / DAY / "recovery"
        self.path = self.src / "binary/cfb_current.parquet"
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"current sample")
        self.hist = self.src / "binary/schedules/parquet/2025.parquet"
        self.hist.parent.mkdir(parents=True)
        self.hist.write_bytes(b"history sample")
        self.rows = [fixture(1, "2026-12-23T01:30:00Z"), fixture(2, "2026-12-23T19:00:00Z")]
        self.report = dict(action_authority=False, source_capture_only=True, created_at_utc="2026-12-23T04:02:11Z",
                           binary_sources=[dict(name="cfb_current.parquet", status="CAPTURED",
                               url="https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/main/"
                                   "schedules/parquet/cfb_schedules_2026.parquet",
                               path="binary/cfb_current.parquet", sha256=daily.digest(self.path),
                               retrieved_at_utc="2026-12-23T04:02:10Z")])
        self.seal()

    def seal(self):
        for path in self.root.rglob("*.json"):
            path.unlink()
        daily.write(self.src/"report.json", self.report)
        daily.write(self.src/"manifest.json", daily.manifest(self.src))
        daily.write(self.root/"stage_receipt.json", dict(
            schema="sports.daily_card_stage.v1", stage="raw-recovery", status="ACQUIRED", date=DAY,
            run_id="334", run_attempt="1", code_sha=CONTEXT["GITHUB_SHA"], action_authority=False,
            bundle=DAY+"/recovery", bundle_manifest_sha256=daily.digest(self.src/"manifest.json"),
            started_at_utc="2026-12-23T04:02:00Z", finished_at_utc="2026-12-23T04:02:12Z"))
        daily.write(self.root/"stage_manifest.json", daily.manifest(self.root, "stage_manifest.json"))

    def classify(self, drift=False):
        from harness import cfb_v1_port as port
        frozen = pd.DataFrame([dict(game_id=99, **{col: 0.0 for col in port.FEATURES})])
        replay = frozen.copy()
        if drift:
            replay.loc[0, port.FEATURES[0]] = 1.0

        def frames(path):
            if path == self.path:
                return pd.DataFrame(self.rows)
            if path == self.hist:
                return pd.DataFrame([fixture(99, "2025-10-01T12:00:00Z", completed=True,
                                            home_points=3, away_points=7)])
            return frozen.copy()

        with patch.dict(os.environ, CONTEXT), patch.object(producer, "dt", wraps=dt) as mod, \
                patch.object(port, "build_state", return_value=replay), patch.object(pd, "read_parquet", frames):
            mod.datetime.now.return_value = NOW
            mod.timedelta = dt.timedelta
            try:
                producer.prepare(self.src, self.root/"unused")
            except ValueError as exc:
                return str(exc), bowl.diagnose(self.src, DAY, exc, clock=NOW)
            self.fail("veto not exercised")

    def test_verified_gate_keeps_non_success_status(self):
        reason, held = self.classify()
        self.assertIn("POSTSEASON_WEEK_RESET_HOLD", reason)
        self.assertEqual(held["reason"], "MODEL_NOT_APPROVED:CFB_POSTSEASON_WEEK_RESET_HOLD")
        self.assertEqual(held["status"], "BLOCKED_OR_FAILED")
        self.assertFalse(held["action_authority"])
        self.assertFalse(held["publication_eligible"])
        self.assertNotIn("card", held)
        self.assertEqual(held["native_forecast_count"], 0)
        scope = held["bowl_scope"]
        self.assertEqual(scope["slate_event_count"], 1)
        self.assertEqual(scope["slate_prestart_count"], 0)
        self.assertEqual(scope["pending_7d_event_ids"], [2])
        self.assertEqual(scope["source"]["sha256"], daily.digest(self.path))
        json.dumps(held, allow_nan=False)

    def test_replay_failure_remains_a_crash(self):
        self.assertEqual(self.classify(drift=True), ("FROZEN_CFB_FEATURE_REPLAY_MISMATCH", None))

    def test_spoofed_text_cannot_classify(self):
        for cause in [ValueError(next(iter(bowl._HOLDS))), RuntimeError("prepare_cfb_current:EXIT_1")]:
            self.assertIsNone(bowl.diagnose(self.src, DAY, cause, clock=NOW))

    def test_no_mixed_or_unverified_slates(self):
        for i, values in [(0, dict(season_type="regular")), (0, dict(away_division="fcs")),
                          (1, dict(start_time_tbd=True)), (1, dict(season=2025)), (1, dict(game_id=1))]:
            with self.subTest(values=values):
                with patch.dict(self.rows[i], values):
                    self.assertIsNone(self.classify()[1])
        self.rows.append(fixture(3, "2026-12-24T00:15:00Z", season_type="regular"))
        self.assertIsNone(self.classify()[1])

    def test_unknown_catalog_or_week1_is_not_a_bowl(self):
        with patch.object(bowl, "_policy", return_value=None):
            self.assertIsNone(self.classify()[1])
        self.rows[1]["season_type"] = "regular"
        self.assertEqual(self.classify(), ("USE_REGISTERED_WEEK1_SELECTED_ARM", None))

    def test_receipt_hash_and_scope_are_mandatory(self):
        self.report["binary_sources"][0]["sha256"] = "0"*64
        self.seal()
        with self.assertRaisesRegex(ValueError, "CFB_SCOPE_BOWL_SOURCE"):
            self.classify()
