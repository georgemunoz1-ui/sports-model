import copy
import datetime as dt
import json
import unittest
from scripts import standing_health_triage as t
from scripts.standing_review_watch import inspect_reviews


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.reg = json.loads((t.ROOT / t.REGISTER).read_text())
        self.sessions = t.read_sessions(t.ROOT / t.LEDGER)
        self.now = t.stamp("2026-12-20T14:00:00Z")
        self.card = next(c for c in self.reg["issues"] if c["issue_id"] == "REL-ARCHIVE-001")
        self.card["status"] = "FIX-IN-PROGRESS"
        self.card["last_material_change_at_utc"] = "2026-12-05T00:00:00Z"
        self.card["escalation"]["next_action_at_utc"] = "2026-12-22T14:00:00Z"
        self.card["escalation"]["recorded_at_utc"] = "2026-12-20T12:00:00Z"
        self.card.update(t.seal(self.card))
    def run_check(self,h=48):
        return inspect_reviews(self.reg,self.sessions,self.now,h)
    def test_deadline(self):
        previous = copy.deepcopy(self.reg)
        self.assertIn("REL-ARCHIVE-001", [v["issue_id"] for v in self.run_check()["upcoming"]])
        self.assertNotIn("REL-ARCHIVE-001", [v["issue_id"] for v in self.run_check(47)["upcoming"]])
        self.assertEqual(previous,self.reg)
    def test_expired_review(self):
        self.now += dt.timedelta(hours=48)
        self.assertIn("REL-ARCHIVE-001:ESCALATION_REVIEW_OVERDUE",self.run_check()["validation_errors"])
    def test_unreviewed_aging(self):
        self.card.pop("escalation")
        self.card["last_material_change_at_utc"] = "2026-12-07T13:00:00Z"
        self.card.update(t.seal(self.card))
        self.assertIn("REL-ARCHIVE-001", [v["issue_id"] for v in self.run_check()["upcoming"]])
        self.now += dt.timedelta(days=1)
        self.assertIn("REL-ARCHIVE-001:AGED_ESCALATION_INCOMPLETE",self.run_check()["validation_errors"])
    def test_preserve_controls(self):
        self.card["evidence"][0]["sha256"] = "0"*64
        result = self.run_check()
        self.assertIn("REL-ARCHIVE-001:CARD_HASH_MISMATCH",result["validation_errors"])
        self.assertTrue(any("EVIDENCE_HASH_MISMATCH" in s for s in result["validation_errors"]))
        self.assertFalse(result["action_authority"])
        self.assertFalse(result["official_release_eligible"])
    def test_bound_horizon(self):
        for hours in (0,169):
            with self.assertRaises(ValueError):
                self.run_check(hours)
