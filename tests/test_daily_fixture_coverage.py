"""Source admission and hold receipts only. The tests never issue forecasts."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import yaml

from scripts import daily_fixture_coverage as fc


DAY = "2026-12-06"
DATE = dt.date.fromisoformat(DAY)
AT = dt.datetime.fromisoformat("2026-12-06T20:35:05+00:00")
CAPTURE = "2026-12-06T20:34:09Z"


def captured(eid="401937096", start="2026-12-06T20:30Z", phase="regular-season",
             state="pre", name="STATUS_SCHEDULED", observed=CAPTURE):
    teams = [{"homeAway": side, "team": {"id": tid, "displayName": label}} for side, tid, label in
             [("away", "21", "Away"), ("home", "10", "Home")]]
    typ = {"name": name, "state": state, "completed": state == "post"}
    comp = {"id": eid, "date": start, "competitors": teams, "status": {"type": typ}}
    return {"event": {"id": eid, "date": start, "season": {"slug": phase}, "competitions": [comp]},
            "source_sha256": "d" * 64, "retrieved_at_utc": observed}


class FixtureCoverage(unittest.TestCase):
    def test_elapsed_scheduled_requires_recheck_and_stays_held(self):
        r = captured()
        self.assertTrue(fc.stale_nba_schedule(r["event"], CAPTURE, DATE))
        row = fc.fixture_disposition("nba", r, DAY, AT)
        self.assertEqual(row["reason"], "PROVIDER_SCHEDULED_AFTER_START")
        self.assertEqual(row["status_recheck"]["status"], "UNACQUIRED")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            updated = captured(state="in", name="STATUS_IN_PROGRESS")["event"]
            raw = json.dumps({"header": updated}).encode()
            (root / "raw.json").write_bytes(raw)
            src = {"status": "CAPTURED", "http_status": 200, "kind": "elapsed_schedule_recheck",
                   "league": "nba", "url": fc.NBA_SUMMARY + r["event"]["id"], "raw_path": "raw.json",
                   "requested_at_utc": CAPTURE, "retrieved_at_utc": "2026-12-06T20:35Z",
                   "raw_sha256": hashlib.sha256(raw).hexdigest()}
            row = fc.fixture_disposition("nba", r, DAY, AT, root=root, sources=[src])
            self.assertEqual(row["reason"], "PROVIDER_SCHEDULED_AFTER_START")
            self.assertEqual(row["status_recheck"]["status"], "STATUS_IN_PROGRESS")
            self.assertEqual(row["status_recheck"]["source_sha256"], src["raw_sha256"])
            updated["competitions"][0]["competitors"].reverse()
            updated["competitions"][0]["competitors"][0]["team"]["id"] = "999"
            raw = json.dumps({"header": updated}).encode()
            (root / "raw.json").write_bytes(raw)
            src["raw_sha256"] = hashlib.sha256(raw).hexdigest()
            row = fc.fixture_disposition("nba", r, DAY, AT, root=root, sources=[src])
            self.assertEqual(row["status_recheck"]["status"], "RECHECK_REFUSED")
            self.assertIn("MISMATCH", row["status_recheck"]["reason"])
            self.assertEqual(row["reason"], "PROVIDER_SCHEDULED_AFTER_START")

    def test_clock_floor_and_source_phase_precede_issue(self):
        r = captured(start="2026-12-06T20:35:05Z")
        self.assertFalse(fc.stale_nba_schedule(r["event"], CAPTURE, DATE))
        self.assertEqual(fc.fixture_disposition("nba", r, DAY, AT)["reason"], "START_REACHED_BEFORE_PACKAGE")
        self.assertEqual(fc.fixture_disposition("nhl", captured(state="in", name="STATUS_IN_PROGRESS"),
                                               DAY, AT)["reason"], "PROVIDER_STATUS_NOT_SCHEDULED")
        self.assertIsNone(fc.fixture_disposition("nba", captured(start="2026-12-07T02:00Z"), DAY, AT)["reason"])
        self.assertIsNone(fc.fixture_disposition("nba", captured(start="2026-12-07T09:00Z"), DAY, AT))
        with self.assertRaisesRegex(ValueError, "CLOCK"):
            fc.fixture_disposition("nba", captured(observed="2026-12-06T21:30Z"), DAY, AT)

    def test_mls_semifinal_stays_in_schedule_with_zero_issuance(self):
        rec = captured(eid="401937447", phase="western-conference-playoffs---semifinals")
        item = fc.fixture_disposition("mls", rec, DAY, AT)
        row, = fc.held_rows("mls", DAY, [], [item])
        self.assertEqual(row["reason"], "OUTSIDE_REGULAR_SEASON_MODEL_SCOPE")
        self.assertEqual(row["event_id"], "MLS:401937447")
        self.assertEqual(row["forecast_status"], "UNAVAILABLE")
        self.assertFalse(row["action_authority"])
        self.assertNotIn("model_p", row)
        with self.assertRaisesRegex(ValueError, "HELD_FIXTURE_IDENTITY"):
            fc.held_rows("mls", DAY, [item], [item])

    def test_coverage_counts_held_games_and_empty_denominator(self):
        rec = captured(eid="3", start="2026-12-06T23:30Z", phase="playoffs")
        hold = fc.fixture_disposition("mls", rec, DAY, AT)
        stats = fc.observed_coverage([], [hold], set(), AT)
        self.assertEqual(stats["pregame_coverage"], 0)
        self.assertEqual(stats["coverage_breach_event_ids"], ["MLS:3"])
        later = dt.datetime.fromisoformat("2026-12-07T01:00:00+00:00")
        stats = fc.observed_coverage([], [hold], set(), later)
        self.assertEqual(stats["observed_forecast_coverage"], 0)
        self.assertIsNone(stats["pregame_coverage"])

    def test_cbb_scope_precedes_timing_with_original_reason_retained(self):
        def source(i, eligible):
            return {"event_id": "CBB:" + str(i), "home_id": "1", "away_id": "2" if eligible else "3",
                    "home_team": "Home", "away_team": "Away", "start_time_utc": "2026-12-06T17:00Z",
                    "both_d1": eligible, "season_type": 2}
        a, b, c = source(1, True), source(2, False), source(3, True)
        native = [{**x, "forecast_status": "UNAVAILABLE", "reason": "NOT_SCHEDULED_PRE_START"} for x in [a, b]]
        slate = {"date": "20261206", "timezone": "America/Los_Angeles", "events": [a, b, c]}
        rows = fc.cbb_dispositions(slate, native, DAY, {"1", "2"}, AT)
        self.assertEqual([r["disposition"] for r in rows],
                         ["MISSED_PREGAME_WINDOW", "OUTSIDE_VERIFIED_D1_PAIR", "MISSING_FROM_NATIVE"])
        self.assertEqual(rows[1]["native_reason"], "NOT_SCHEDULED_PRE_START")
        with self.assertRaisesRegex(ValueError, "CBB_DIVISION_SCOPE_UNVERIFIED"):
            fc.cbb_dispositions(slate, native, DAY, {"1", "2", "3"}, AT)

    def test_research_overlaps_health_but_registration_and_publication_require_admission(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/daily-card.yml"
        wf = yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(wf["on"]["schedule"], [{"cron": "17 12 * * *"}])
        jobs = wf["jobs"]
        self.assertNotIn("needs", jobs["source_date"])
        self.assertNotIn("pull_request", jobs["source_date"]["if"])
        self.assertEqual(set(jobs["validate"]["needs"]), {"checks", "source_date"})
        for job in ("operational", "recovery"):
            self.assertEqual(jobs[job]["needs"], "source_date")
        for job in ("cfb_card", "seasonal_models", "basketball_hockey", "cbb_card", "nfl_card", "cbb_snapshot", "subdivision_census"):
            self.assertIn("source_date", jobs[job]["needs"])
            self.assertIn("needs.source_date.result == 'success'", jobs[job]["if"])
            self.assertIn("needs.source_date.outputs.attempt", jobs[job]["if"])
            self.assertNotEqual(jobs[job].get("permissions", {}).get("contents"), "write")
        self.assertIn("subdivision_census", jobs["finalize"]["needs"])
        for job in ("register_cbb", "register", "finalize"):
            self.assertIn("validate", jobs[job]["needs"])
            self.assertIn("needs.validate.result == 'success'", jobs[job]["if"])


if __name__ == "__main__":
    unittest.main()
