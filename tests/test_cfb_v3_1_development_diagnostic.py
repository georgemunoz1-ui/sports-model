"""Synthetic integrity and numerical tests for the development-only diagnostic."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.calibration_v3_1 import cfb_development_diagnostic as d


class DiagnosticTests(unittest.TestCase):
    def test_exact_affine(self):
        x=np.arange(-15,16,dtype=float)
        a,b,r2=d.fit_moments(d.moments(x,2+1.3*x))
        np.testing.assert_allclose([a,b,r2],[2,1.3,1],rtol=1e-12,atol=1e-12)

    def test_direction_and_equivalence(self):
        self.assertEqual(d.classify(1.02,[.96,1.08]),"PRACTICAL_EQUIVALENCE")
        self.assertEqual(d.classify(1.30,[1.18,1.42]),"MATERIAL_COMPRESSION")
        self.assertEqual(d.classify(.75,[.65,.85]),"MATERIAL_OVER_PROJECTION")
        self.assertEqual(d.classify(1.40,[.85,1.95]),"INSUFFICIENT_PRECISION")
        self.assertEqual(d.classify(1.08,[1.02,1.15]),"COMPRESSION_DIRECTION_MATERIALITY_UNCERTAIN")
        self.assertTrue(d.classify(-.2,[-.4,-.01]).startswith("BLOCKED"))

    def test_block_counts_and_determinism(self):
        keys=[(2011,1),(2011,2),(2011,3),(2012,1),(2012,2)]
        for length in (1,2,4):
            w=d.block_weights(keys,reps=300,seed=7,length=length)
            np.testing.assert_array_equal(w[:,:3].sum(axis=1),np.full(300,3))
            np.testing.assert_array_equal(w[:,3:].sum(axis=1),np.full(300,2))
            np.testing.assert_array_equal(w,d.block_weights(keys,reps=300,seed=7,length=length))

    def test_per_game_weighting_matches_direct_expansion(self):
        x1=np.arange(40,dtype=float); y1=1+x1
        x2=np.arange(8,dtype=float); y2=7+2*x2
        m=np.stack([d.moments(x1,y1),d.moments(x2,y2)])
        actual=d.fit_moments(np.array([2,1])@m)
        expected=d.fit_moments(d.moments(np.r_[x1,x1,x2],np.r_[y1,y1,y2]))
        np.testing.assert_allclose(actual,expected)

    def test_holdout_rejected_before_numeric_access(self):
        with self.assertRaisesRegex(ValueError,"HOLDOUT"):
            d.reconcile(pd.DataFrame({"season":[2023]}),pd.DataFrame({"season":[2010]}))

    def test_predicate_filtered_reads(self):
        with patch.object(d.pd,"read_parquet",side_effect=[pd.DataFrame(),pd.DataFrame()]) as read, \
             patch.object(d,"reconcile",return_value=(None,None)):
            d.load_development({"inputs":{"oof":{"path":"oof.parquet"},"features":{"path":"features.parquet"}}})
        self.assertEqual(read.call_args_list[0].kwargs["filters"],[("season",">=",2011),("season","<=",2022)])
        self.assertEqual(read.call_args_list[1].kwargs["filters"],[("season","<=",2022)])

    def test_degenerate_and_insufficient_intervals(self):
        _,b,_=d.fit_moments(d.moments(np.ones(20),np.arange(20)))
        self.assertTrue(np.isnan(b))
        self.assertIsNone(d.interval([np.nan,1.0,2.0]))


if __name__=="__main__":
    unittest.main()
