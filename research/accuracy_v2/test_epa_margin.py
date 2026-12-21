import json
import os
import unittest
from unittest.mock import patch

from . import epa_margin as e


class EPATests(unittest.TestCase):
    def test_temporal_fit(self):
        train = [(2020,-.1,-3),(2021,.1,7)]
        a,b,counts = e._fit(train+[(2022,55,99)],2022)
        self.assertAlmostEqual(a,2)
        self.assertAlmostEqual(b,50)
        self.assertEqual(counts,{-3:1,7:1})
        with self.assertRaises(ValueError):
            e._fit(train,2021)

    def test_integer_margin(self):
        hist = {-7:1,-3:4,0:2,3:4,7:1}
        d = e._law(hist,2)
        self.assertEqual(set(d),set(hist))
        self.assertAlmostEqual(sum(d.values()),1)
        self.assertAlmostEqual(sum(m*p for m,p in d.items()),2)
        self.assertAlmostEqual(e._decision(d,3),d[7]/(1-d[3]))
        self.assertAlmostEqual(e._decision(e._law(hist,0),0),.5)
        with self.assertRaises(ValueError):
            e._law(hist,8)

    def test_host_guard(self):
        with patch.dict(os.environ,GITHUB_ACTIONS="false"), self.assertRaises(RuntimeError):
            e.report()

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS")=="true","Hosted archive only")
    def test_readback(self):
        result = e.report()
        self.assertFalse(result["action_authority"])
        if result["status"] == "HOLD":
            self.assertEqual(result["reason"],"RJ006_PINNED_FEATURES_MISSING")
            self.assertIsNone(result["n"])
        else:
            self.assertEqual(result["n"],816)
            for arm in result["metrics"].values():
                for market,n in (("moneyline",815),("spread",797)):
                    s = arm[market]
                    self.assertEqual(s["n"],n)
                    self.assertAlmostEqual(s["base_rate"],s["positives"]/n)
                    self.assertAlmostEqual(s["brier"],s["reliability"]-s["resolution"]+
                                           s["uncertainty"]+s["within_variance"]-2*s["within_covariance"])
        print("EPA_R2",json.dumps(result,allow_nan=False),flush=True)
