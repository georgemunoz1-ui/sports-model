"""Deterministic exposure and support controls for the hosted test suite."""
import math
import os
import unittest
from unittest.mock import patch

import numpy as np

import goalie as g


class Goalies(unittest.TestCase):
    def test_environment(self):
        with patch.dict(os.environ, {"GITHUB_ACTIONS":"false"}):
            self.assertRaises(RuntimeError, g.run, None, None)

    def test_expected_exposure(self):
        minutes = np.array([10., 60., 65.])
        shots = np.array([3, 26, 41])
        weight = np.array([.5, .25, .25])
        means = g.exposure_means(minutes, shots, weight)
        self.assertAlmostEqual(weight@shots, weight@means)
        self.assertAlmostEqual(means[1]/means[0], 6)
        self.assertTrue(0 < means[0] < means[2])
        self.assertRaises(ValueError, g.exposure_means, minutes*0, shots, weight)

    def test_exposure_support(self):
        # The fixed workload cannot produce more saves than shots.
        self.assertEqual(g.component(6, 5, .9, False), 0.)
        self.assertAlmostEqual(g.component(5, 5, .9, False), .9**5)
        self.assertAlmostEqual(g.component(0, 5., .9, True), math.exp(-4.5))
        self.assertGreater(g.component(6, 5., .9, True), 0.)
        for pois in (True, False):
            self.assertAlmostEqual(sum(g.pmf(k,[2,5],[.3,.7],.87,pois) for k in range(70)), 1.)

    def test_unphysical_draws(self):
        x = np.full(g.N, 27, dtype=int)
        self.assertRaises(ValueError, g.support, x, x-1)
        self.assertRaises(ValueError, g.support, -x, x)
        self.assertRaises(ValueError, g.support, x.astype(float), x)
        self.assertRaises(ValueError, g.support, x[:-1], x[:-1])

    def test_row_flags_and_histogram(self):
        s = np.repeat([23,25], g.N//2)
        stats, hist = g.support(s,s+1)
        self.assertEqual((stats['gaps'],stats['gap_count'],stats['flag']), ('24',1,'GAPS'))
        self.assertEqual((stats['over_n'],stats['under_n']),(g.N//2,g.N//2))
        self.assertEqual((sum(hist), hist[24]),(g.N,0))
        self.assertEqual(g.support(s+4,s+6)[0]['flag'],'ONE_SIDED')


if __name__ == '__main__':
    unittest.main()
