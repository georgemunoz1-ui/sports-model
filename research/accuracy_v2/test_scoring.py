"""Synthetic known-answer comparisons. No forecast or card generation."""
from unittest import TestCase
from math import log
from .oos_audit import brier_skill_score, crps_discrete, run_oos_lambda_audit
from .scoring import (
    binary_scores, crps_for_ensemble, distribution_scores, interval_score,
    paired_bss_ci, score_breakdown,
)
from .test_selection import sample


class ScoringTests(TestCase):
    def test_empirical_crps(self):
        xs = [4., -1., 4., 12., 5.]
        ws = [.1, .1, .3, .5, 0.]
        for y in [-7, -1, 2, 4, 17]:
            expected = sum(a*abs(x-y) for x, a in zip(xs, ws))
            expected -= .5*sum(a*b*abs(x-z) for x, a in zip(xs, ws) for z, b in zip(xs, ws))
            self.assertAlmostEqual(crps_discrete(xs, y, ws), expected)
            self.assertAlmostEqual(crps_for_ensemble(xs, y, [a*10 for a in ws]), expected)
        self.assertEqual(crps_discrete([3], -1), 4.)
        self.assertEqual(crps_discrete([0, 2], 1, [1e308, 1e308]), .5)

    def test_invalid_inputs(self):
        for weights in ([0, 0], [-1, 2], [1], [1, float("inf")]):
            self.assertRaises(ValueError, crps_discrete, [1, 2], 1, weights)
        self.assertRaises(ValueError, crps_discrete, [], 0)
        self.assertRaises(ValueError, crps_discrete, [float("nan")], 0)
        self.assertRaises(ValueError, binary_scores, [.9], [2])
        self.assertRaises(ValueError, interval_score, 0, 2, 1)

    def test_weighted_binary_and_murphy(self):
        s = binary_scores([.1, .2, .2, .8], [0, 1, 0, 1], [1, 2, 1, 1], bins=2)
        self.assertAlmostEqual(s["log_loss"], -(log(.9)+2*log(.2)+2*log(.8))/5)
        self.assertAlmostEqual(s["brier"], (.01+2*.64+.04+.04)/5)
        self.assertNotEqual(s["binned"]["bin_correction"], 0)
        for view in (s, s["binned"]):
            self.assertAlmostEqual(view["reliability"]-view["resolution"]
                                   +view["uncertainty"]+view["bin_correction"], s["brier"])
        self.assertIsNone(binary_scores([0], [1])["log_loss"])
        self.assertEqual(binary_scores([0, 1], [1, 1], [0, 1])["log_loss"], 0.)

    def test_interval(self):
        self.assertEqual(interval_score(-1, 0, 10), 20)
        self.assertEqual(interval_score(12, 0, 10), 30)
        s = distribution_scores([0, 2, 4], 2, [1, 8, 1])
        self.assertEqual((s["lower80"], s["upper80"], s["coverage80"], s["mis80"]), (0, 2, 1, 2))

    def test_paired_bootstrap(self):
        self.assertIsNone(brier_skill_score(.2, 0.))
        self.assertIsNone(brier_skill_score(.2, None))
        self.assertAlmostEqual(brier_skill_score(.20, .25), .2)
        p = [.1, .1, .5]
        q = [.5]*3
        s = paired_bss_ci(p, q, [0]*3, ['a','a','b'], [1,1,2], 199, 7)
        self.assertEqual(s["n_games"], 2)
        self.assertAlmostEqual(s["bss"], .48)
        self.assertEqual(s, paired_bss_ci([.1,.5], [.5,.5], [0,0], ['a','b'], n_boot=199, seed=7))
        self.assertIsNone(paired_bss_ci(p, q, [0]*3, ['a']*3)["ci_lo"])
        self.assertIsNone(paired_bss_ci(p, [0,0,.5], [0]*3, ['a','a','b'])["ci_hi"])

    def test_oos_retains_binary_denominators(self):
        rows = [sample(i) for i in range(1, 5)]
        rows[2].update(observed=1, distributions={'native': {'draws':[0, 2]}})
        stats, held = run_oos_lambda_audit(rows, first_test_date="2026-12-02", n_boot=99)
        s = stats[0]
        self.assertEqual(len(held), 3)
        self.assertAlmostEqual(s['oos_bss'], 1-s['scores']['blend']['brier']/s['scores']['fair']['brier'])
        self.assertEqual(s['scores']['native']['distribution_n'], 1)
        self.assertEqual(s['scores']['native']['crps'], .5)
        self.assertIsNone(s['scores']['blend']['crps'])
        self.assertEqual(s['scores']['no_skill']['brier'], .25)
        self.assertFalse(s['approved'])
        self.assertEqual(score_breakdown([]), {})
