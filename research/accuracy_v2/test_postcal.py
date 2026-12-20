from unittest import TestCase

from .postcal import challengers, conformal_interval, venn_abers
from .select_pick import calibration_diagnostic
from .test_selection import sample


class PostCalibrationTests(TestCase):
    def test_tied_scores_and_pooled_violations(self):
        self.assertEqual(venn_abers([.5, .5], [1, 0], .5), (1/3, 2/3))
        self.assertEqual(venn_abers([.2, .8], [1, 0], .5), (1/3, 2/3))
        self.assertEqual(venn_abers([.2, .8], [0, 1], .5), (0, 1))
        for x, y in [([], []), ([.4], [True]), ([.3, .4], [0]), ([float("nan")], [1])]:
            with self.assertRaises(ValueError):
                venn_abers(x, y, .5)

    def test_split_rank_and_unsupported_level(self):
        self.assertEqual(conformal_interval(2, [3, 1, 2, 4]), (-2, 6))
        self.assertIsNone(conformal_interval(2, [1, 2, 3]))
        with self.assertRaises(ValueError):
            conformal_interval(2, [-1])

    def test_challengers(self):
        x = [.2, .4, .6, .8]
        y = [0, 0, 1, 1]
        low, mid, high = [challengers(x, y, p) for p in (.3, .5, .7)]
        for k in ("beta", "platt", "isotonic"):
            self.assertLess(low[k], mid[k])
            self.assertAlmostEqual(mid[k], .5, places=5)
            self.assertLess(mid[k], high[k])
        with self.assertRaises(ValueError):
            challengers(x, [0]*4, .5)

    def test_held_out_by_resolution_and_contract(self):
        current = sample(5)
        current.pop("outcome")
        hist = [sample(1), dict(sample(2), outcome=0)]
        expected = calibration_diagnostic(hist, current)
        self.assertFalse(expected["action"])
        self.assertEqual(expected["official_units"], 0)
        self.assertEqual(expected["n_games"], 2)
        self.assertAlmostEqual(expected["width"], 1/3)
        extra = [dict(sample(1), snapshot_hash="rev", issued_at="2026-12-01T16:01:00Z"),
                 dict(sample(3), resolved_at="2026-12-05T15:00:00Z", resolved_on="2026-12-05"),
                 dict(sample(4), side="home"), sample(5), sample(6),
                 dict(sample(2), settlement_id="regulation")]
        self.assertEqual(calibration_diagnostic(hist+extra, current), expected)
        self.assertIsNone(calibration_diagnostic(hist[:1], current)["width"])
