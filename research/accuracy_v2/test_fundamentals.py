"""Synthetic tests only. No forecasts on historical or current games."""
import unittest
import numpy as np
from . import fundamentals as f


def row(i, **options):
    r = dict(event_id=str(i), home_team='AAA', away_team='BBB', home_score=3,away_score=1,
             start_time_utc=f'2025-01-{i:02d}T13:00Z',resolved_at_utc=f'2025-01-{i:02d}T16:00Z')
    return {**r,**options}


class TestFundamentals(unittest.TestCase):
    def test_covariance(self):
        m = f.ScoreFilter("NFL",process_sd=.1,rho=.2)
        H = m.design('A','B')
        np.testing.assert_equal(H,[[1,.5,1,0,0,-1],[1,-.5,0,-1,1,0]])
        _,S = m.moments(H)
        K = m.P @ H.T @ np.linalg.inv(S)
        A = np.eye(6)-K@H
        posterior = A@m.P@A.T+K@m.R@K.T
        m.update(H,np.array([10,20]))
        np.testing.assert_allclose(m.P,posterior,atol=1e-10)
        self.assertGreater(np.linalg.eigvalsh(m.P).min(),0)

    def test_future_and_fold_isolation(self):
        rows = [row(1,resolved_at_utc="2025-01-03T13:00Z"),row(2,fold='a'),row(3,fold='a'),row(4)]
        base = f.walk_forward(rows)
        self.assertEqual([r['n_train'] for r in base],[0,0,0,3])
        self.assertEqual(base,f.walk_forward(reversed(rows)))
        rows[2]['home_score'] = 40
        self.assertEqual(f.walk_forward(rows)[:3],base[:3])
        self.assertRaises(ValueError,f.walk_forward,[row(1),row(1)])
        self.assertRaises(ValueError,f.walk_forward,[row(1,start_time_utc='2025-01-01T13:00')])

    def test_tracks_neutral_ties(self):
        for k in f.PRIORS:
            out = f.walk_forward([row(1),row(2)],league=k)
            self.assertGreater(out[-1]['home_p'],out[0]['home_p'])
            self.assertAlmostEqual(sum(out[1][p] for p in ('home_p','tie_p','away_p')),1.)
        out = f.walk_forward([row(1,home_score=1),row(2,neutral=True)],league='MLS')
        self.assertGreater(out[1]['tie_p'],out[0]['tie_p'])
        self.assertAlmostEqual(out[1]['home_decided'],.5)
        self.assertRaises(ValueError,f.walk_forward,[row(1,home_score=1),row(2)],league='NBA')

    def test_nfl_week(self):
        data = [dict(game_id='2025_01_A_B',season=2025,week=1,home_margin=2,total_points=4),
                dict(game_id='2025_02_A_B',season=2025,week=2,home_margin=-2,total_points=4)]
        out = f.nfl_weekly(data)
        self.assertEqual([x['n_train'] for x in out],[0,1])

    def test_player_weighting(self):
        stats = f.empirical_bayes([0.,1.,2.],[1,5,100],1.)
        self.assertLess(stats['weights'][0],stats['weights'][2])
        self.assertAlmostEqual(f.basketball_points(100,.9,[(.6,2,.5),(.4,3,1/3)],.2,.8)['total'],106.)
        rows = [row(i,home_players=list('abcde'),away_players=list('fghij'),possessions=i*10,
                    home_margin=i,stint_id='a') for i in (1,2,3)]
        fit = f.tune_rapm(rows,cutoff_utc='2025-01-03T15:00Z',penalties=[1,10])
        self.assertEqual(fit['validation_possessions'],20)
        self.assertAlmostEqual(fit['weighted_mse'],0.)
