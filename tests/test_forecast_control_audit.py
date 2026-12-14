from datetime import date
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

from scripts import forecast_control_audit as control, recovery_capture


class ForecastControlTests(unittest.TestCase):
    day = date(2026, 12, 6)

    def test_delayed_or_queued_run_cannot_suppress_early_alert(self):
        due = control.slot(self.day)
        self.assertEqual(due, control.instant("2026-12-06T12:17Z"))
        when = control.instant("2026-12-06T12:37Z")
        row = {"id": 42, "event": "schedule", "head_branch": "main", "status": "completed",
               "created_at": "2026-12-06T20:32Z", "run_started_at": "2026-12-06T20:32Z"}
        queued = dict(row, status="queued", created_at=due.isoformat(), run_started_at=due.isoformat())
        wrong_trigger = dict(queued, status="completed", event="workflow_dispatch")
        future = control.watch(self.day, when, [row, queued, wrong_trigger], 15)
        self.assertEqual(future["status"], "START_MISSING")
        self.assertEqual(future["run_ids"], [])
        self.assertLess(when, control.instant("2026-12-06T17:00Z"))
        self.assertEqual(control.watch(self.day, due, [], 15)["status"], "BEFORE_ALERT_DEADLINE")
        late = control.watch(self.day, control.instant(row["run_started_at"]), [row], 15)
        self.assertEqual(late["status"], "START_LATE")
        self.assertEqual((control.instant(late["actual_start"]) - due).total_seconds()/60, 495)
        started = control.watch(self.day, when, [dict(queued, status="in_progress")], 15)
        self.assertEqual(started["status"], "START_OBSERVED")
        self.assertFalse(started["forecast_or_capture_verified"])

    def test_adjacent_github_pages_and_invalid_responses(self):
        with patch.object(control.subprocess, "check_output", return_value=b'{"jobs":[1]}\n{"jobs":[2]}'):
            self.assertEqual(control.pages("test", "jobs"), [1, 2])
        for invalid in (b"", b"{}", b'{"jobs":[1]}{"jobs":null}', b'{"jobs":[]}junk'):
            with patch.object(control.subprocess, "check_output", return_value=invalid), self.assertRaises(ValueError):
                control.pages("test", "jobs")

    def test_missing_aggregate_traces_health_refusal_even_with_research_report(self):
        run = dict(id=42, run_attempt=2, created_at="2026-12-06T12:18Z", head_sha="b"*40)
        jobs = [{"name":"checks", "steps":[{"name":"Enforce retained repository health as the final checks verdict",
                 "conclusion":"failure"}]}, {"name":"finalize","conclusion":"skipped"},
                {"name":"research_coverage_readback","conclusion":"success"}]
        with patch.object(control, "runs_between", return_value=[run]), patch.object(
                control, "pages", side_effect=[[{"name":"research-coverage-2026-12-06-42-2","expired":False}], jobs]) as read:
            report = control.postgame(self.day, Path("."))
        self.assertIn("42/attempts/2/jobs", read.call_args.args[0])
        self.assertEqual(report["status"], "EXPECTED_ONE_DATED_AGGREGATE")
        self.assertEqual(report["found"], 0)
        detail, = report["producer_evidence"]
        self.assertFalse(detail["delivery_verified"])
        self.assertEqual(detail["reason"], "HEALTH_REFUSAL_FINALIZE_SKIPPED")

    def test_absent_weekly_evidence_keeps_seven_unmeasured_dates(self):
        with patch.object(control, "runs_between", return_value=[]):
            report = control.weekly(self.day)
        self.assertEqual(len(report["days"]), 7)
        self.assertTrue(all(r["state"] == "NO_VERIFIABLE_DATED_CARD" for r in report["days"]))
        self.assertEqual(report["measured_trend"], [])

    def test_provenance_audit_detects_missing_times_and_changed_teams(self):
        row = {"league": "nba", "verified_pregame": True, "event_id": "NBA:1", "model_id": "v1", "winner": "B",
               "away": "A", "home": "B", "start_utc": "2026-12-06T21:00Z", "winner_probability": .6,
               "forecast_review": "native/review.json", "exact_contracts": [{"snapshot": {
                   "product": "total", "settlement": "incl_ot", "line": 201.5, "side": "over",
                   "retrieved": "2026-12-06T19:00Z", "source_sha256": control.sha(b"original bytes")}}]}
        review = {"parent_writer_utc": "2026-12-06T20:00Z", "parent_input_cutoff_utc": "2026-12-06T19:00Z",
                  "rows": [{"event_id": "NBA:1", "model_id": "v1", "parent_row_sha256": "f"*64}]}
        receipt = dict(receipt_id="key", event_id="NBA:1", product="home_win_binary", model_id="v1",
                       run_id=10, output_hash="f"*64, tie_policy="EXCLUDE_UNSUPPORTED_TIE", input_snapshot_hash="b"*64,
                       start_time_utc=row["start_utc"], home_team="B", away_team="A", probabilities={"analytic": .6})
        with TemporaryDirectory() as temp:
            path = Path(temp) / "card.zip"
            files = {"board.json": [row], row["forecast_review"]: review,
                     "report.json": {"date": str(self.day), "schema": "sports.daily_card_aggregate.v1", "board_rows": 1}}
            with ZipFile(path, "w") as z:
                manifest = {}
                for name, obj in files.items():
                    data = json.dumps(obj).encode()
                    z.writestr(name, data)
                    manifest[name] = hashlib.sha256(data).hexdigest()
                z.writestr("manifest.json", json.dumps(manifest))
            raw = Path(temp) / "source.zip"
            with ZipFile(raw, "w") as z:
                z.writestr("raw/test.json", b"original bytes")
            registry = {"forecasts": {"key": receipt}}
            report = control.audit(path, registry, 10, raw)
            self.assertEqual(report["unresolved_rows"], 1)
            self.assertEqual(report["issue_counts"], {"EXACT_CONTRACT_RECEIPT_UNVERIFIED": 1,
                                                      "PROVIDER_OBSERVATION_TIME_MISSING": 1})
            receipt["away_team"] = "C"
            self.assertEqual(control.audit(path, registry, 10, raw)["issue_counts"]["EXACT_WINNER_RECEIPT_UNVERIFIED"], 1)

    def test_denied_provider_has_no_usable_capture_or_stale_fallback(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            prior = root / "raw" / "prior.json"
            prior.parent.mkdir()
            prior.write_bytes(b'{"stale":true}')
            url = "https://provider.example/market"
            with patch("urllib.request.urlopen", side_effect=HTTPError(url, 401, "Unauthorized", {}, None)):
                rec, parsed = recovery_capture.capture(root, ("nfl", "quote", url, 2))
            self.assertIsNone(parsed)
            self.assertEqual(rec["status"], "FAILED")
            self.assertEqual(rec["error_type"], "HTTPError")
            self.assertFalse(rec["historical_pregame_eligibility"])
            self.assertNotIn("raw_path", rec)
            self.assertEqual(list(prior.parent.iterdir()), [prior])
