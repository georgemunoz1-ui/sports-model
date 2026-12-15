"""Source timing regressions. No model execution, registration or issued contracts."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import daily_card_workflow as daily, daily_nfl_status_capture as subject
from scripts import forecast_provenance as ledger
from scripts.nfl_official_status import retain

DAY = "2026-12-14"


class KickoffTiming(unittest.TestCase):
    def test_dec14_stale_source_and_exact_boundary(self):
        games = [{"event_id": "2026_14_PIT_JAX", "start_time_utc": "2026-12-15T01:15:00Z"}]
        fetched = daily.instant("2026-12-14T12:26:30.271015Z")
        checks = subject.kickoff_checks(games, "2026-12-12T21:31:00Z", fetched)
        self.assertEqual(checks[0]["edition_age_seconds_at_kickoff"], 186240)
        self.assertEqual(checks[0]["clock_hold"], "NFL_REPORT_EDITION_STALE")
        self.assertEqual(checks[0]["earliest_valid_edition_utc"], "2026-12-14T01:15:00+00:00")
        for edition, code in (("2026-12-14T01:14:59Z", 2), ("2026-12-14T01:15:00Z", 0)):
            fresh = subject.kickoff_checks(games, edition, fetched)
            self.assertEqual(subject.exit_code({"status": "CAPTURED_SOURCE_ONLY",
                                                "kickoff_checks": fresh}), code)
        with self.assertRaisesRegex(ValueError, "EDITION_OR_CLOCK"):
            subject.kickoff_checks(games, "2026-12-14T13:00:00Z", fetched)
        self.assertEqual(subject.exit_code({"status": "HELD_STALE_EDITION"}), 2)

    def test_mixed_clocks_and_empty_slate(self):
        games = [{"event_id": str(i), "start_time_utc": start} for i, start in enumerate(
            ["2026-12-14T11:00Z", "2026-12-14T19:00Z", "2026-12-15T03:00Z"])]
        checks = subject.kickoff_checks(games, "2026-12-14T02:00Z", daily.instant("2026-12-14T11:00Z"))
        self.assertEqual([r["clock_hold"] for r in checks],
                         ["NFL_WEEKLY_CAPTURE_AFTER_START", None, "NFL_REPORT_EDITION_STALE"])
        self.assertEqual(subject.exit_code({"status": "CAPTURED_SOURCE_ONLY", "kickoff_checks": checks}), 2)
        self.assertEqual(subject.exit_code({"status": "NO_REGULAR_SEASON_FIXTURES", "fixtures": []}), 0)
        self.assertEqual(subject.exit_code({"status": "HELD_SOURCE_UNVERIFIED"}), 2)

    def test_total_failure_reason_requires_matching_stage(self):
        from scripts.nfl_contract_products import status_directory
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "GITHUB_RUN_ID": "3", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_SHA": "a"*40}):
            inputs = Path(folder) / "inputs" / DAY
            weekly = Path(folder) / "official-status"
            daily.write(inputs.parent / "stage_manifest.json", {})
            daily.write(weekly / "capture_result.json", {
                "status": "HELD_STALE_EDITION", "date": DAY, "run_id": "3", "run_attempt": "1",
                "source_code_sha": "a"*40,
                "operational_stage_manifest_sha256": daily.digest(inputs.parent / "stage_manifest.json")})
            daily.write(weekly / "stage_manifest.json", daily.manifest(weekly, "stage_manifest.json"))
            with self.assertRaisesRegex(ValueError, "NFL_REPORT_EDITION_STALE"):
                status_directory(inputs, DAY)
            with self.assertRaisesRegex(ValueError, "NFL_STATUS_STAGE_BINDING"):
                status_directory(inputs, "2026-12-15")

    def test_kickoff_hold_replayed_from_raw_bytes(self):
        def capture(season, week, folder):
            url = f"https://www.nfl.com/news/nfl-week-{week}-injury-report-{season}-season"
            raw = f'<link rel="canonical" href="{url}"><time dateTime="2026-12-14T01:14:59Z">'
            source = retain(folder, raw.encode())
            receipt = retain(folder, json.dumps({"url":url, "status":200, "sha256": source["sha256"],
                "start_utc":"2026-12-14T12:26:30Z", "fetched_utc":"2026-12-14T12:26:30Z"}).encode())
            daily.write(folder/"manifest.json", {"source":source, "receipt":receipt})

        games = [{"week":14, "event_id":"2026_14_PIT_JAX", "start_time_utc":"2026-12-15T01:15Z"}]
        code = "a"*40
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "GITHUB_RUN_ID":"3", "GITHUB_RUN_ATTEMPT":"1", "GITHUB_ACTIONS":"false"}), \
                patch.object(subject, "capture", side_effect=capture), \
                patch.object(subject.subprocess, "check_output", return_value=code), \
                patch.object(daily, "now", return_value=daily.instant("2026-12-14T12:26:30Z")), \
                patch.object(daily, "nfl_schedule", return_value=(games, {"sha256":"b"*64}, None, 2026, {})):
            root = Path(folder)
            op = root / f"evidence-raw-operational-{DAY}-3-1"
            weekly = root / "nfl-weekly-status"
            bundle = op / DAY / "operational"
            daily.write(bundle / "report.json", {"test":True})
            daily.write(bundle / "manifest.json", daily.manifest(bundle))
            stage = {"stage":"raw-operational", "date":DAY, "status":"ACQUIRED", "run_id":"3",
                     "run_attempt":"1", "code_sha":code, "action_authority":False,
                     "bundle_manifest_sha256":daily.digest(bundle/"manifest.json")}
            daily.write(op/"stage_receipt.json", stage)
            daily.write(op/"stage_manifest.json", daily.manifest(op, "stage_manifest.json"))
            stages = {"raw-operational":dict(stage, artifact=op.name,
                stage_manifest_sha256=daily.digest(op/"stage_manifest.json"))}
            result = subject.collect(DAY, op, weekly)
            self.assertEqual(result["status"], "CAPTURED_SOURCE_ONLY")
            self.assertEqual(subject.exit_code(result), 2)
            _, findings = ledger.weekly_nfl_readback(root, stages, DAY, "3", "1")
            self.assertEqual(findings[0]["reason"], "NFL_REPORT_EDITION_STALE")
            result["kickoff_checks"][0]["clock_hold"] = None
            (weekly/"capture_result.json").write_text(json.dumps(result))
            (weekly/"stage_manifest.json").write_text(json.dumps(daily.manifest(weekly, "stage_manifest.json")))
            with self.assertRaisesRegex(ValueError, "NFL_WEEKLY_KICKOFF_CLOCK_MISMATCH"):
                ledger.weekly_nfl_readback(root, stages, DAY, "3", "1")
