"""Source-only daily job wiring, including a failed upstream/native path."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

from scripts import daily_nfl_status_capture as subject
from scripts import daily_card_workflow as daily
from scripts.nfl_official_status import retain


DAY = "2026-12-06"
NOW = daily.instant("2026-12-06T21:00:00Z")


class WeeklyStatusCapture(unittest.TestCase):
    def test_independent_job_archives_source_and_failure(self):
        wf = yaml.load((daily.ROOT / ".github/workflows/daily-card.yml").read_text(), Loader=yaml.BaseLoader)
        job = wf["jobs"]["nfl_weekly_status"]
        self.assertEqual(set(job["needs"]), {"native_admission", "operational"})
        self.assertIn("nfl_weekly_status", wf["jobs"]["nfl_card"]["needs"])
        self.assertIn("always()", wf["jobs"]["nfl_card"]["if"])
        self.assertEqual(job["steps"][-1]["if"], "always()")

        def stub_capture(season, week, dest):
            url = "https://www.nfl.com/news/nfl-week-13-injury-report-2026-season"
            html = f'<link rel="canonical" href="{url}"><time dateTime="2026-12-06T16:00:00Z">'
            src = retain(dest, html.encode())
            rec = retain(dest, json.dumps({"url": url, "status": 200, "start_utc": "2026-12-06T20:59:00Z",
                                           "fetched_utc": "2026-12-06T20:59:05Z", "sha256": src["sha256"]}).encode())
            daily.write(dest / "manifest.json", {"source": src, "receipt": rec})

        with tempfile.TemporaryDirectory() as folder, patch.object(daily, "now", return_value=NOW), \
                patch.dict(os.environ, {"GITHUB_RUN_ID": "3", "GITHUB_RUN_ATTEMPT": "1"}):
            root = Path(folder)
            inputs = root / "inputs"
            bundle = inputs / DAY / "operational"
            daily.write(bundle / "report.json", {"test_fixture": True})
            daily.write(bundle / "manifest.json", daily.manifest(bundle))
            code = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=daily.ROOT, text=True).strip()
            daily.write(inputs / "stage_receipt.json", {"date": DAY, "stage": "raw-operational", "status": "ACQUIRED",
                        "code_sha": code, "action_authority": False, "run_id": "3", "run_attempt": "1",
                        "bundle_manifest_sha256": daily.digest(bundle / "manifest.json")})
            daily.write(inputs / "stage_manifest.json", daily.manifest(inputs))
            schedule = [{"week": 13, "event_id": eid, "start_time_utc": when} for eid, when in
                        [("early", "2026-12-06T18:00Z"), ("late", "2026-12-07T01:20Z")]]
            with patch.object(daily, "nfl_schedule", return_value=(schedule, {"sha256":"d"*64}, None, 2026, {})):
                with patch.object(subject, "capture", side_effect=stub_capture):
                    result = subject.collect(DAY, inputs, root / "ok")
                self.assertEqual(result["status"], "CAPTURED_SOURCE_ONLY")
                self.assertEqual([r["captured_before_scheduled_start"] for r in result["fixtures"]], [False, True])
                self.assertFalse(result["weekly_status_input_consumed"])
                self.assertFalse(result["corrected_totals_produced"])
                daily.verify_manifest(root / "ok", "stage_manifest.json")
                with patch.object(subject, "capture", side_effect=OSError("offline")):
                    held = subject.collect(DAY, inputs, root / "failed")
                self.assertEqual(held["status"], "HELD_SOURCE_UNVERIFIED")
                daily.verify_manifest(root / "failed", "stage_manifest.json")
