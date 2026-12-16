"""Static and synthetic controls. No forecast runner or historical sampling."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

import numpy as np
import pandas as pd

import football as f


class FootballTests(unittest.TestCase):
    def test_football_host_only(self):
        with patch.dict('os.environ', {'GITHUB_ACTIONS':'false'}):
            with self.assertRaisesRegex(ValueError, 'hosted'):
                f.run(Path('never'),Path('never'))

    def test_vector_support(self):
        self.assertEqual(f.joint([[1,-2,1,1,-3]]).tolist(), [[1,-2,1,1,-3]])
        for v in [[-1,0,0,0,0],[0,0,1,2,1],[1,0,1.5,0,0]]:
            with self.assertRaises(ValueError):
                f.joint([v])

    def test_prior_days(self):
        obj = SimpleNamespace(vectors=[[0]*5]*6,shares=[.6]*6,
                              prior_ids=['2022-01-0'+str(i) for i in range(1,7)])
        f.history(obj,'2022-01-07')
        with self.assertRaises(ValueError):
            f.history(obj,'2022-01-06')
        obj.prior_ids[-1] = obj.prior_ids[-2]
        with self.assertRaises(ValueError):
            f.history(obj,'2022-01-07')

    def test_shrinkage_uses_effective_observations(self):
        n,p = f.prior_mass(np.ones(8))
        self.assertEqual(n,8)
        self.assertAlmostEqual(p,.2)
        self.assertGreater(f.prior_mass(np.array([1.]*7+[4]))[1],p)
        with self.assertRaises(ValueError):
            f.prior_mass(np.array([1.,np.nan]))

    def test_eligibility_and_snap_weights(self):
        bank=pd.DataFrame(dict(player_id=['a','b','c','d'],position=['RB','WR','RB','RB'],
                               snap=[.25,.25,.25,.5],day=['2022-10-01']*4,
                               receipt_date=['2023-09-08']*4))
        args=(bank,'a','RB')
        indices,w=f.donor_weights(*args,'2023-10-01',.25)
        self.assertEqual(indices.tolist(),[2,3])
        np.testing.assert_allclose(w,[2/3,1/3])
        with self.assertRaises(ValueError):
            f.donor_weights(*args,'2023-09-08',.25)
        with self.assertRaises(ValueError):
            f.donor_weights(bank,'b','WR','2023-10-01',.25)
