"""Independent synthetic controls for the hosted paired analysis."""
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
import paired as p


class PairedTests(unittest.TestCase):
    def test_holm_stepdown_and_monotonicity(self):
        values = {'07': .001, '08': .010, '09': .012, '10': .030, '11': .040}
        corrected = p.holm(values)
        np.testing.assert_allclose([corrected[k]['holm_p'] for k in values], [.005, .04, .04, .06, .06])
        self.assertEqual([corrected[k]['reject'] for k in values], [True]*3+[False]*2)
        self.assertEqual(corrected['11']['rank'], 5)
        self.assertAlmostEqual(corrected['10']['cutoff'], .025)

    def test_holm_tie_and_boundary(self):
        r = p.holm({'E': .95, 'D': 1., 'C': .1, 'B': .01, 'A': .01})
        self.assertEqual(r['A']['rank'], 1)
        self.assertEqual(r['A']['holm_p'], r['B']['holm_p'])
        self.assertTrue(r['B']['reject'])
        self.assertEqual(r['E']['holm_p'], 1.)

    def test_reject_bad_family(self):
        values = dict.fromkeys('ABCDE', .1)
        for bad in [None, '0.01', True, np.nan, np.inf, -.02, 1.01]:
            with self.assertRaises(ValueError):
                p.holm(dict(values, A=bad))
        for n in [4, 6]:
            with self.assertRaises(ValueError):
                p.holm(dict.fromkeys('ABCDEF'[:n], .1))

    def test_season_boundary_and_empty_dates(self):
        self.assertEqual([len(grid) for grid in p.calendar('NFL')], [15,15])
        self.assertEqual(len(p.calendar('NBA')[0]), 14)
        self.assertEqual(len(p.calendar('NHL')[0]), 16)
        self.assertIn('2023_05', p.calendar('NFL')[0])
        self.assertIn('2026-12-03', p.calendar('NBA')[0])
        self.assertIn('2026-12-02', p.calendar('NHL')[0])
        z = p.circular(np.array([[4,1],[3,2]]), 5, 3)
        np.testing.assert_array_equal(z, [[4,0,1,1,2],[3,4,0,2,3]])

    def test_row_weighted_ratio(self):
        sums = np.array([-.4,.1,0.])
        n = np.array([4,1,0])
        ix = np.array([[0,1,2],[0,0,1],[1,2,2]])
        np.testing.assert_allclose(p.paired_delta(sums,n,ix),[-.06,-.7/9,.1])
        with self.assertRaises(ValueError):
            p.paired_delta(sums,n,np.array([[2,2,2]]))

    def test_centered_tail_with_ties(self):
        x = np.array([-.5]*38+[0.,-.75])
        r = p.infer(-.5,x)
        self.assertEqual(r['extreme'],1)
        self.assertAlmostEqual(r['p'],2/41)
        self.assertEqual((r['lo'],r['hi']),(-.75,-.25))
        for values in [np.full(40, -.01), np.array([np.nan]*40)]:
            with self.assertRaises(ValueError):
                p.infer(-.01,values)

    def test_complete_candidate_sets(self):
        f = pd.DataFrame(dict(event=['g']*4, player_id=['a','a','b','b'],
                              block=['2023_06']*4, market=['c','y']*2,
                              baseline_brier=[.2,.4,.1,.1], adjusted_brier=[.1,.3,.1,.1]))
        c = p.composite(f, ('c','y'))
        np.testing.assert_allclose(c.adjusted_brier-c.baseline_brier,[-.1,0.])
        for bad in [f.iloc[:-1],pd.concat([f,f.iloc[:1]])]:
            with self.assertRaises(ValueError):
                p.composite(bad, ('c','y'))

    def test_invalid_pair_metadata(self):
        g = p.calendar('NHL')[0]
        f = pd.DataFrame(dict(event=['g','g'],player_id=['a','b'],block=g[:1]*2,
                              market=['shots_on_goal','goalie_saves'],
                              baseline_brier=[.5,.4],adjusted_brier=[.3,.4]))
        p.validate('NHL',f,g)
        for bad in [f.assign(block=g[:2]),f.assign(block='2025-11-05'),
                    f.assign(baseline_brier=-1.), f.assign(adjusted_brier=np.nan),
                    f.assign(adjusted_mae=.1), f.iloc[:1],pd.concat([f,f])]:
            with self.assertRaises(ValueError):
                p.validate('NHL',bad,g)

    def test_host_only(self):
        with patch.dict('os.environ', {'GITHUB_ACTIONS':'false'}):
            with self.assertRaises(ValueError):
                p.scheme('NFL',2)
            with self.assertRaises(ValueError):
                p.run({},None)


if __name__ == '__main__':
    unittest.main()
