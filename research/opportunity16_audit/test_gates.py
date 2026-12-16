"""Synthetic controls. No archived records or production writes."""
from types import SimpleNamespace as Row
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import gates as g
import replay
import hosted


class GateTests(unittest.TestCase):
    def setUp(self):
        self.x = np.array([1,2,3,3])
        self.meta = dict(draws=4,line=2.5,adjusted=2.25,over=.5,q10=1,q50=2,q90=3)

    def test_sample(self):
        z,h = g.sample_stats(self.x,Row(**self.meta))
        self.assertIsNone(z['normal_equiv'])
        self.assertEqual(h.tolist(),[0,1,1,2])

    def test_metadata_changes(self):
        for k,v in [('draws',3),('line',2),('over',.25),('adjusted',np.nan),
                    ('q90',2),('q50',1),('q10',0),('q10',True)]:
            with self.subTest(k=k),self.assertRaises(ValueError):
                g.sample_stats(self.x,Row(**{**self.meta,k:v}))

    def test_draws(self):
        for x in [np.array([]),self.x.reshape(2,2),self.x.astype(bool),
                  -self.x,self.x.astype(float),np.array([1,2,2,4])]:
            with self.subTest(x=x),self.assertRaises(ValueError):
                g.sample_stats(x,Row(**self.meta))

    def test_flags(self):
        y = np.array([1,1,3,3])
        z,_ = g.sample_stats(y,Row(**dict(self.meta,adjusted=2,q50=1)))
        self.assertEqual(z['gaps'],'2')
        self.assertEqual(g.live_gate(dict(z,disposition='CONDITIONAL')), 'HOLD_REVIEW_GAPS')
        self.assertEqual(g.live_gate(dict(z,disposition='COUNTERFACTUAL')), 'WITHHOLD_COUNTERFACTUAL')
        self.assertEqual(g.live_gate(dict(z,disposition='SUPPRESSED')), 'WITHHOLD_SUPPRESSED')
        self.assertIn('ONE_SIDED',g.live_gate(dict(z,disposition='CONDITIONAL',under_n=0)))

    def test_joint(self):
        x=np.array([[6,2,1,2,9,8,7,3]])
        g.check_joint(x)
        for col in [3,4,5,6,7]:
            y=x.copy()
            y[0,col]+=1
            with self.assertRaises(ValueError):
                g.check_joint(y)

    def test_duplicate_keys(self):
        with self.assertRaises(ValueError):
            g.unique(pd.DataFrame({'id':[1,1]}),['id'])

    def test_score(self):
        f=pd.DataFrame(dict(line=[.5],actual=[1],baseline_over=[.5],
                            over=[.75],baseline_brier=[.25],adjusted_brier=[.0625]))
        g.validate_losses(f)
        for key in f.columns:
            bad=f.copy()
            bad[key]=0
            with self.subTest(key=key),self.assertRaises(ValueError):
                g.validate_losses(bad)

    def test_missing_pair(self):
        x=pd.DataFrame(dict(event=['x'],player_id=['p'],market=['t'],actual=[1]))
        with self.assertRaises(ValueError):
            g.paired_keys(x,x.iloc[:0],['actual'])

    def test_tampered_input(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'fake.zip'
            p.write_bytes(b'changed')
            with self.assertRaises(ValueError):
                g.inspect_zip(p,dict(size_in_bytes=7,digest='sha256:'+'0'*64))

    def test_signed_yards_and_smoothing(self):
        y=np.array([-6,0,0,2])
        with self.assertRaises(ValueError):
            replay.support(y,.5)
        stats,h=replay.support(y,.5,signed=True,smooth=True)
        self.assertEqual(h,{'min':-6,'counts':[1,0,0,0,0,0,2,0,1]})
        self.assertEqual(stats['raw_over'],.25)
        self.assertEqual(stats['p_over'],.3)
        self.assertEqual(stats['over_n']+stats['under_n'],stats['n'])

    def test_constant_is_flagged(self):
        z,_=replay.support(np.array([2,2,2]),1.5)
        self.assertIn('CONSTANT',z['flags'])
        self.assertIn('ONE_SIDED',z['flags'])
        for line in [1,True,np.nan,np.inf]:
            with self.assertRaises(ValueError):
                replay.support(self.x,line)

    def test_retention_separate(self):
        seats = dict.fromkeys(hosted.SEATS,.001)
        self.assertFalse(hosted.retention(seats)['promotion'])
        self.assertEqual(len(hosted.retention(seats)['holm']),5)
        del seats['07']
        self.assertIsNone(hosted.retention(seats)['holm'])
        with self.assertRaises(ValueError):
            hosted.retention(dict(seats,NBA_rotation=.1))

    def test_no_unscoped_run(self):
        with patch.dict('os.environ',{'GITHUB_REF':'refs/heads/main'}):
            with self.assertRaises(ValueError):
                hosted.execute()
