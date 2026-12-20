import json
import os
import unittest
from unittest.mock import patch
from . import threshold_study as study


class ThresholdStudy(unittest.TestCase):
    def test_boundaries(self):
        self.assertTrue(study.flags(-3.5, None)["mu35_to_lt40"])
        self.assertFalse(study.flags(4., None)["mu35_to_lt40"])
        self.assertTrue(study.flags(-4., 1.2)["wide"])
        self.assertTrue(study.flags(0., 1/1.2)["narrow"])
        for bad in (0, -1, float("nan")):
            with self.assertRaises(ValueError):
                study.flags(3., bad)

    def test_paired_weeks(self):
        rows = [dict(game_id=str(i), season=2025, week=i//3+1,
                     delta_mu=4 if i%3 else 0, sigma_ratio=(None, 1.2, 1.)[i%3],
                     db=.125 if i%3 else -.125, dae=1., z2=1.) for i in range(9)]
        result = study.summarize(rows)
        self.assertEqual(result["mu40"]["contrast95"], [.25, .25])
        self.assertEqual(result["wide"]["unidentified"], 3)
        self.assertEqual(result["wide"]["rest"]["n"], 3)
        self.assertIsNone(result["narrow"]["contrast95"])
        with self.assertRaises(ValueError):
            study.summarize(rows + rows)

    def test_restricted(self):
        with patch.dict(os.environ, GITHUB_ACTIONS="false"), self.assertRaises(RuntimeError):
            study.report()

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS") == "true", "Hosted NFL study")
    def test_hosted(self):
        result = study.report()
        cohorts = result.pop("cohorts")
        self.assertFalse(result["action_authority"])
        self.assertEqual(len(result["excluded_ml_ties"]), 1)
        print("NFL_THRESHOLD_SOURCE", json.dumps(result, allow_nan=False), flush=True)
        for key, expected in (("all_decided", 815), ("gap12", 158)):
            for cell in cohorts[key].values():
                self.assertEqual(cell["rest"]["n"]+cell["flag"]["n"]+cell["unidentified"], expected)
        for key, cells in cohorts.items():
            self.assertEqual(cells["mu35"]["flag"]["n"],
                             cells["mu40"]["flag"]["n"]+cells["mu35_to_lt40"]["flag"]["n"])
            print("NFL_THRESHOLDS", key, json.dumps(cells, allow_nan=False), flush=True)
