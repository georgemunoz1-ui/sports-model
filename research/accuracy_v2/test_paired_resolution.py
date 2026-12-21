import unittest

from .paired_resolution import evaluate


class PairedResolutionTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(game_id=f"2024_{i//2+1:02d}_AW_H{i}", season=2024,
                          week=i//2+1, day=f"2024-09-{7+7*(i//2):02d}",
                          train_end="2024-09-01", native=".54", market=".50",
                          rest_interactions=[.1, .9][i%2], conditional=".5", y=i%2)
                     for i in range(6)]

    def test_positive_and_identity(self):
        a = evaluate(self.rows, draws=100)
        self.assertEqual(a, evaluate(reversed(self.rows), draws=100))
        self.assertTrue(a["positive_week_lower_bound"])
        self.assertFalse(a["action_authority"])
        for m in a["metrics"].values():
            self.assertAlmostEqual(m["brier_raw"], m["reliability"] - m["resolution_raw"]
                                   + m["uncertainty"] + m["within_bin_variance"]
                                   - 2*m["within_bin_covariance"])
        self.assertEqual(a["challenger_minus"]["conditional"]["season_week_res_star_ci95"],
                         [.30, .30])

    def test_identical_paired_arms(self):
        rows = [dict(r, conditional=r["rest_interactions"]) for r in self.rows]
        a = evaluate(rows, draws=120)
        self.assertFalse(a["positive_week_lower_bound"])
        for k in ("game", "season_week"):
            self.assertEqual(a["challenger_minus"]["conditional"][k+"_res_star_ci95"], [0, 0])

    def test_rejects_invalid_cohort(self):
        for change in (dict(native=".62"), dict(native=".53999"), dict(week=2),
                       dict(y=.1), dict(conditional="nan"), dict(train_end="2024-09-07")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                evaluate([dict(self.rows[0], **change), *self.rows[1:]], draws=100)
        for rows in ([], self.rows[:2], self.rows + self.rows[:1]):
            with self.assertRaises(ValueError):
                evaluate(rows, draws=100)
