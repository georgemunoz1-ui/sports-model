import json
import os
import unittest
import numpy as np
from . import emos


class TestEmos(unittest.TestCase):
    def test_normal_score(self):
        self.assertAlmostEqual(float(emos.gaussian_crps(0,1,0)),(np.sqrt(2)-1)/np.sqrt(np.pi))
        with self.assertRaises(ValueError):
            emos.gaussian_crps(0,0,0)

    def test_frozen_season(self):
        x = np.arange(120.).reshape(60,2)%7
        y = x[:,0]+np.sin(np.arange(60))
        years = [1]*40+[2]*20
        a = emos.compare(x,y,years,2)
        y[-1] += 100
        b = emos.compare(x,y,years,2)
        self.assertEqual(a["folds"],b["folds"])
        self.assertNotEqual(a["scores"],b["scores"])
        self.assertGreaterEqual(a["folds"][2]["spread_multiplier"],0)
        self.assertEqual(a["n"],20)
        with self.assertRaises(ValueError):
            emos.fit(x,y[:-1])

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS")=="true","Hosted archive")
    def test_archive(self):
        report = emos.report()
        self.assertEqual(report["margin"]["n"],816)
        self.assertFalse(report["action_authority"])
        print("NFL_EMOS",json.dumps(report,allow_nan=False))
