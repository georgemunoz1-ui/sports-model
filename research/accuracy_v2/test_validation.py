import json
import os
import unittest
from unittest.mock import patch

import numpy as np

from . import validation as v


def data():
    return [dict(season=2019 if i < 100 else 2020, game_id=str(i), arm="qb",
                 home_margin=2*(i%3-1), total_points=40+2*(i%4), pred_margin=0,
                 pred_total=41, p_home=.5) for i in range(102)]


class ValidationTests(unittest.TestCase):
    def test_grading_reference(self):
        row = dict(game_id="100",market="total",side_odds="-110",opposite_odds="-110")
        self.assertAlmostEqual(v._recorded_reference([row])["100","total"],.5)
        with self.assertRaises(ValueError):
            v._recorded_reference([row,row])
        with self.assertRaises(ValueError):
            v._recorded_reference([dict(row,side_odds="0")])

    def test_leakage(self):
        rows = data()
        _,pool,tie,baseline = v._fold(rows, 2020)
        rows[-1]["home_margin"] = 88
        _,again,next_tie,ref = v._fold(rows, 2020)
        self.assertTrue(np.array_equal(pool,again))
        self.assertEqual(tie,next_tie)
        self.assertTrue(np.array_equal(baseline[0],ref[0]))
        rows[-1]["game_id"] = "0"
        with self.assertRaises(ValueError):
            v._fold(rows, 2020)

    def test_exact_measure_and_pushes(self):
        def law(pred, pool, tie):
            self.assertEqual(set(pred), {"pred_margin","pred_total","p_home"})
            return np.array([-2,0,2]), np.array([38,40,42]), np.array([.2,.3,.5])
        scores = v._evaluate(data(), [2020], {"100":{"total":40}, "101":{"spread":2}}, law)
        self.assertEqual(scores["binary"]["moneyline"]["n_push"],1)
        self.assertEqual(scores["binary"]["spread"]["n_push"],1)
        self.assertEqual(scores["binary"]["total"]["n_push"],1)
        self.assertEqual(scores["n_scored"],2)
        self.assertAlmostEqual(scores["binary"]["moneyline"]["candidate"]["brier"], (1-5/7)**2)
        self.assertEqual(scores["distributions"]["margin"]["candidate"]["mis80"],4)

    def test_missing_support_is_visible(self):
        def law(pred, pool, tie):
            if pred["pred_total"]==41:
                raise ValueError("JOINT_SCORE_SUPPORT_MISSING")
            return np.array([-2,0,2]), np.array([38,40,42]), np.array([.2,.3,.5])
        rows = data()
        rows[-1]["pred_total"] = 42
        scores = v._evaluate(rows,[2020],{},law)
        self.assertEqual(scores["held"][0]["game_id"],"100")
        self.assertEqual(scores["n_scored"],1)

    def test_archive_guard(self):
        with patch.dict(os.environ, {"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(RuntimeError):
                v.report()

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS")=="true", "Hosted historical evaluation only")
    def test_hosted_scores(self):
        result = v.report()
        self.assertEqual(result["n_scored"]+len(result["held"]),1615)
        self.assertEqual(result["folds"][-1]["prior_n"],1599)
        self.assertFalse(result["action_authority"])
        print("NFL_VALIDATION_V2", json.dumps(v.compact(result), allow_nan=False, sort_keys=True), flush=True)
