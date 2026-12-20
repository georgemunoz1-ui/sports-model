"""Regression cases for run 114. Synthetic health evidence only."""
import unittest

from scripts.daily_research_eligibility import FAILURE, OVERDUE, REQUIRED_CONTROLS, verify_health


class AdmissionControls(unittest.TestCase):
    def setUp(self):
        self.lines = [*REQUIRED_CONTROLS, "CURRENT_DATA_READINESS: CURRENT",
                      f"[FAIL] {FAILURE}", *["  " + line for line in sorted(OVERDUE)],
                      "REPOSITORY_HEALTH_RED — 1 fail, 0 warn",
                      f"Fix FAILs before new work: {[FAILURE]}"]

    def verify(self):
        receipt = {"run_id": "1", "run_attempt": "1", "checked_out_sha": "a" * 40,
                   "exit_code": 1, "release_clearance": False, "action_authority": False}
        verify_health(receipt, "\n".join(self.lines), "1", "1", "a" * 40)

    def test_known_debt_only(self):
        self.verify()

    def test_standing_health_failure_names_expected_control(self):
        self.lines[2] = self.lines[2].replace("[OK ]", "[FAIL]")
        with self.assertRaisesRegex(ValueError, "standing-health issue evidence and hash chain"):
            self.verify()

    def test_duplicate_controls(self):
        for control in REQUIRED_CONTROLS:
            with self.subTest(control=control):
                self.lines.insert(0, control)
                with self.assertRaisesRegex(ValueError, "observed 2"):
                    self.verify()
                self.lines.pop(0)

    def test_contradictory_triage_error_rejected(self):
        self.lines.insert(0, "       TRIAGE_ERROR: REL-ARCHIVE-001:AGED_ESCALATION_INCOMPLETE")
        with self.assertRaisesRegex(ValueError, "Contradictory triage"):
            self.verify()
