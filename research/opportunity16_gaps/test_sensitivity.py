import unittest
import numpy as np
from sensitivity import half_lines, ats, pinned


class TestLookup(unittest.TestCase):
    def test_total(self):
        d = dict(support=[120, 121, 124], masses=[.2, .7, .1])
        lines = np.array([120.5])
        np.testing.assert_allclose(half_lines(d, lines), [[.2, 0, .8]])
        np.testing.assert_allclose(half_lines(d, lines, -1), [[.9, 0, .1]])

    def test_home_handicap(self):
        d = dict(support=[-4, -3, 5], masses=[.2, .3, .5])
        np.testing.assert_allclose(half_lines(d, -np.array([3.5])), [[.2, 0, .8]])

    def test_shrink(self):
        a = ats._apply(np.array([[1/17, 0, 16/17], [1., 0., 0.]]), .25)
        np.testing.assert_allclose(a, [[1/3, 0, 2/3], [1, 0, 0]])

    def test_fail_closed(self):
        with self.assertRaises(ValueError):
            pinned('protocol.json', b'{}')
        with self.assertRaises(ValueError):
            half_lines(dict(support=[3, 9], masses=[.1, .8]), np.array([3.5]))
        with self.assertRaises(ValueError):
            half_lines(dict(support=[3, 9], masses=[.1, .9]), np.array([3]))
