import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts import current_recovery as c, daily_health_readback as h
from scripts import rj006_recovery as n, daily_research_eligibility as gate


class Recovery(unittest.TestCase):
    def test_restored_but_quarantined(self):
        job = c.current_jobs()[n.JOB]
        self.assertEqual((job["units_done"],job["units_total"],job["status"]),(5,6,"BLOCKED_EXTERNAL"))
        self.assertFalse(job["quarantine"]["eligible_for_features"])
        self.assertFalse(job["quarantine"]["eligible_for_grading"])
        self.assertEqual(job["deadline_utc"],"2026-09-09T00:00:00Z")
        self.assertTrue(job["verified_recovery"]["offline_lookup"])
        self.assertFalse(job["verified_recovery"]["default_eligible"])
        self.assertFalse(job["verified_recovery"]["prospective_paper_armed"])
        self.assertEqual(job["remaining_components"],["PROSPECTIVE_PAPER_WORKFLOW_ARMED"])

    def test_offline_lookup_is_required(self):
        from unittest.mock import patch
        from scripts import nfl_shadow_registry
        entry = nfl_shadow_registry.lookup(c.ROOT)
        with patch.object(nfl_shadow_registry,"lookup",return_value=dict(entry,live_authority=True)):
            with self.assertRaisesRegex(ValueError,"OFFLINE_SCOPE"):
                c.current_jobs()

    def test_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for f in [n.RECEIPT, *json.loads((c.ROOT/n.RECEIPT).read_bytes())["files"],
                      *json.loads((c.ROOT/n.RECEIPT).read_bytes())["prior_recovery_pins"]]:
                (root/f).parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(c.ROOT/f,root/f)
            self.assertEqual(n.verify(root)["source_pins"],15)
            for name in (n.V2+"/features.csv",n.V1+"/INVALIDATION.json",n.RECEIPT):
                (root/name).write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    n.verify(root)
                shutil.copyfile(c.ROOT/name,root/name)

    def test_readback_is_not_admission(self):
        r = dict(observed_at_utc="2026-12-21T15:00:00Z",run_id="1",run_attempt="1",
                 checked_out_sha="a"*40,exit_code=1,release_clearance=False,action_authority=False)
        args = dict(run_id="1",attempt="1",sha="a"*40)
        body = "\n".join(sorted(gate.OVERDUE))
        out = h.report(r,body,**args)
        self.assertTrue(out["overdue_transcript_matches"])
        self.assertFalse(out["registration_authority"])
        self.assertIsNotNone(out["research_exception_transcript_rejection"])
        self.assertFalse(h.report(r,body.replace("5/6","4/6"),**args)["overdue_transcript_matches"])
        with self.assertRaises(ValueError):
            h.report(dict(r,run_id="2"),body,**args)
