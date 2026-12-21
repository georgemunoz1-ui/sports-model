import unittest
from .team_replay import compare, replay


class EstimatorAudit(unittest.TestCase):
    def test_dallas_does_not_clear_on_gate_sample(self):
        result = compare(47.02531035, 46.911, 46.615, 34.66185314)
        self.assertTrue(result["threshold_conflict"])
        self.assertAlmostEqual(result["gate_sample_gap_pp"], 11.95314686)
        self.assertEqual(result["status"], "HOLD")
        self.assertFalse(result["action_authority"])

    def test_two_sided_inclusive_screen(self):
        for sign in (1, -1):
            p = 50 + sign * 12
            self.assertFalse(compare(p, p, p, 50)["threshold_conflict"])
            self.assertTrue(compare(p, p, 50, 50)["threshold_conflict"])
        with self.assertRaises(ValueError):
            compare(float("nan"), 10, 10, 10)
        with self.assertRaises(ValueError):
            replay(b"{}")
