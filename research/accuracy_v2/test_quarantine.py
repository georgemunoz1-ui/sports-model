import json
import os
import unittest
from . import quarantine as q
from . import nfl_joint as joint
from .test_nfl_joint import EVENT, CUTOFF, P, quotes


class Bridge(unittest.TestCase):
    def test_split(self):
        for mu,s in ((3.,12.),(-4.,13.),(0.,8.)):
            r = q.decompose_quarantine_gap(mu,s,3.,.54,q.NORMAL.cdf(3/12))
            self.assertAlmostEqual(r["mu_pp"]+r["sigma_pp"]+r["shape_pp"],r["gap_pp"])
            if mu==3:
                self.assertAlmostEqual(r["mu_pp"],0.)
                self.assertAlmostEqual(r["sigma_pp"],0.)
                self.assertNotEqual(r["shape_pp"],0.)

    def test_no_inversion(self):
        for mu,p in ((0,.5),(0,.7),(3,.45),(-3,.5)):
            r = q.decompose_quarantine_gap(2,13,mu,.62,p)
            self.assertIsNone(r["sigma_pp"])
            self.assertIsNone(r["sigma_ratio"])
        with self.assertRaises(ValueError):
            q.decompose_quarantine_gap(2,0,2,.62,.53)

    def test_market_blind_law(self):
        pairs, flag = joint.paired_quotes(quotes(),EVENT,CUTOFF,.4)
        self.assertEqual(flag["flag"],"FIT_QUARANTINE")
        pool = ([(.51,.49),(-.51,-.49),(0.,0.)]*40,.1)
        original = joint.settle(P,pool,pairs)
        pairs["margin","AWAY"]["line"] = 2
        pairs["margin","HOME"]["line"] = -2
        changed = joint.settle(P,pool,pairs)
        self.assertEqual(original["joint"],changed["joint"])
        a,b = original["quarantine_gap"],changed["quarantine_gap"]
        self.assertAlmostEqual(a["gap_pp"],flag["gap_pp"])
        self.assertEqual(a["sigma_mod"],b["sigma_mod"])
        self.assertNotEqual(a["sigma_ratio"],b["sigma_ratio"])

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS")=="true","Hosted historical screen")
    def test_archive(self):
        result = q.archived_screen()
        self.assertEqual(result["all_decided"]["n"],815)
        self.assertFalse(result["action_authority"])
        print("NFL_GAP_SCREEN",json.dumps(result,allow_nan=False),flush=True)
