"""Offline checks for retained NBA/NHL source and enrollment failures."""
import json
from pathlib import Path
import tempfile
import unittest

from scripts import research_coverage_readback as report


class AvailabilityHoldReadback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.receipt = dict(stage="nba", source_bundle="bundle.json",
                            status="AVAILABILITY_FIT_UNENROLLED",
                            started_at_utc="2026-12-14T12:00Z", finished_at_utc="2026-12-14T12:02Z")
        self.fixture = dict(event_id="NBA:1", home_id="1", away_id="2", home_team="A", away_team="B",
                            start_time_utc="2026-12-15T01:00Z")
        self.item = dict(event=self.fixture.copy(), team_report={"sha256": "a"*64},
                         hold={"reason": "AVAILABILITY_STALE"})
        self.bundle = dict(league="nba", evaluated_utc="2026-12-14T12:01Z", events={"NBA:1": self.item})
        self.hold = dict(reason=self.receipt["status"], team_report=self.item["team_report"],
                         source_hold=self.item["hold"], evaluation_utc=self.bundle["evaluated_utc"])
        self.holds = {"NBA:1": self.hold}

    def check(self):
        path = self.root / self.receipt["source_bundle"]
        path.write_text(json.dumps(self.bundle))
        return report.availability_blockers(self.root, self.receipt, {path.name: report.digest(path)},
                                            self.holds, [self.fixture])["NBA:1"]

    def test_two_distinct_failures(self):
        result = self.check()
        self.assertTrue(result["availability_fit_unenrolled"])
        self.assertEqual(result["availability_source_hold"], "AVAILABILITY_STALE")
        self.assertNotIn("winner_draws", result)

    def test_one_fit_failure(self):
        del self.item["hold"]
        self.hold["source_hold"] = None
        self.assertIsNone(self.check()["availability_source_hold"])

    def test_missing_report(self):
        self.item.clear()
        self.hold.update(team_report=None, source_hold={"reason": "AVAILABILITY_MISSING"})
        self.assertEqual(self.check()["availability_source_hold"], "AVAILABILITY_MISSING")

    def test_only_source_fails(self):
        self.receipt["status"] = "AVAILABILITY_SOURCE_HELD"
        self.bundle["fit"] = {"sha256": "b"*64}
        self.hold["reason"] = "AVAILABILITY_STALE"
        self.assertFalse(self.check()["availability_fit_unenrolled"])

    def test_source_hold_cannot_be_erased(self):
        self.hold["source_hold"] = None
        with self.assertRaisesRegex(ValueError, "HOLD_SOURCE_MISMATCH"):
            self.check()

    def test_binding_cannot_change(self):
        self.hold["team_report"] = {"sha256": "c"*64}
        with self.assertRaisesRegex(ValueError, "HOLD_CAPTURE_BINDING"):
            self.check()

    def test_no_disappearing_event(self):
        self.holds.clear()
        with self.assertRaisesRegex(ValueError, "HOLD_CENSUS_INCOMPLETE"):
            self.check()

    def test_future_capture(self):
        self.bundle["evaluated_utc"] = "2026-12-14T12:03Z"
        with self.assertRaisesRegex(ValueError, "HOLD_BUNDLE_IDENTITY"):
            self.check()

    def test_false_enrollment(self):
        self.receipt["status"] = "AVAILABILITY_SOURCE_HELD"
        with self.assertRaisesRegex(ValueError, "HOLD_FIT_STATUS"):
            self.check()
