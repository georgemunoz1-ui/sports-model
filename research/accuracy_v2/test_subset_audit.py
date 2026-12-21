import json
import os
import unittest
from unittest.mock import patch
from . import subset_audit as audit


class Subsets(unittest.TestCase):
    def test_no_result_in_tags(self):
        r = dict(market="ATS",threshold=-3.5,model_prob=.60,market_prob=.48)
        labels = audit.tags(r,-4)
        self.assertTrue({"near_key","gap_12pp_plus","confidence_60_70","direction_conflict",
                         "model_side_archive_dog"} <= set(labels))
        self.assertEqual(labels,audit.tags(dict(r,outcome=0),-4))
        self.assertIn("off_key",audit.tags(dict(r,threshold=4),-4))

    def test_no_duplicate_or_mixed(self):
        r = dict(game_id="2023_01_A_B",market="ATS")
        for other in (r,dict(r,game_id="2023_01_C_D",market="ML")):
            with self.assertRaises(ValueError):
                audit.summarize([r,other])
        with patch.dict(os.environ,GITHUB_ACTIONS="false"), self.assertRaises(RuntimeError):
            audit.report()

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS")=="true","Hosted paired replay")
    def test_hosted(self):
        r = audit.report()
        self.assertEqual(r["n_fixtures"],816)
        self.assertEqual(r["excluded_push_or_tie"],dict(ML=1,ATS=19,TOTAL=5))
        self.assertFalse(r["action_authority"])
        for market in ("ML","ATS","TOTAL"):
            rows = {k.split("/")[1]:v for k,v in r["cells"].items() if k.startswith(market+"/")}
            for prefix in ("gap_","confidence_","model_side_"):
                self.assertEqual(sum(v["n"] for k,v in rows.items() if k.startswith(prefix)),rows["all"]["n"])
            print("NFL_SUBSET",market,json.dumps(rows,allow_nan=False,sort_keys=True),flush=True)
