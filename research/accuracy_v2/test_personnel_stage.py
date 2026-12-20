"""Stage separation, cutoff and tamper controls."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import personnel_stage as stage
from . import test_personnel_inference as fixtures
from scripts.daily_nfl_recovery import MODEL_SHA256


class TestStarterStage(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.day = "2026-12-20"
        self.path = self.root/"native.json"
        self.card = dict(as_of_utc=fixtures.NOW, generated_at_utc=self.day+"T17:07Z", forecasts=[
            dict(event_id=fixtures.KEY, away_team="JAX", home_team="HOU", start_time_utc=fixtures.START)])
        stage.daily.write(self.path, self.card)

    def run_stage(self):
        digest = stage.daily.digest(self.path)
        rec = stage.run_stage(self.day, self.root/"inputs", self.root, self.path, self.card)
        self.assertEqual(stage.daily.digest(self.path), digest)
        rec.update(card_sha256=digest, finished_at_utc=self.day+"T17:20Z")
        output = self.root/rec["nfl_starter_path"]
        self.assertEqual(stage.daily.digest(output), rec["nfl_starter_sha256"])
        report = stage.daily.read(output)
        stage.verify(report, self.card, rec)
        return report, rec

    def test_missing_session_holds_every_native_event(self):
        report, rec = self.run_stage()
        self.assertEqual(rec["nfl_starter_count"], 0)
        self.assertEqual(report["events"][fixtures.KEY]["status"], "HOLD")
        with self.assertRaises(ValueError):
            stage.verify(report, self.card, dict(rec, nfl_starter_count=1))

    def test_independent_shadow_and_refusals(self):
        fixture = fixtures.ConfirmedPersonnel()
        fixture.setUp()
        result = fixture.run_case()
        result.pop("identity")
        result["trace"]["artifact_sha256"] = MODEL_SHA256
        result["identity"] = stage._digest(result)
        item = dict(status="RESEARCH_ONLY", roster=fixture.roster, result=result,
                    computed_utc=self.day+"T17:13Z")
        with patch.object(stage, "_prepare", return_value=({"state_id":"d"*64},)), \
             patch.object(stage, "_one", return_value=item):
            report, rec = self.run_stage()
        self.assertEqual(rec["nfl_starter_count"], 1)
        saved = report["events"][fixtures.KEY]
        for target, change in ((saved, dict(computed_utc=fixtures.START)),
                               (saved["result"], dict(action_authority=True)),
                               (saved["roster"], dict(status="HOLD")),
                               (saved["result"]["joint"], dict(mean_margin=99))):
            with patch.dict(target, change), self.assertRaises(ValueError):
                stage.verify(report, self.card, rec)
