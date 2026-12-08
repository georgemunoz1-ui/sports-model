"""Validate the original evidence without generating any real-game forecasts."""
from collections import Counter
import gzip
import json

import numpy as np
import unittest

from research import form_matchup_nfl_margin as adapter


class NFLMarginSourceTests(unittest.TestCase):
    def test_native_fold_and_evaluation_census(self):
        evidence = json.loads(gzip.decompress(adapter._read(adapter.ROOT / adapter.EXTRACT)))
        audit = evidence["verification_only"]
        combined = {r["game_id"]: r for r in evidence["combined_oof"]}
        schedule = adapter.nfl._adapt(adapter.archive._verified_csv(adapter.archive.SCHEDULE, adapter.archive.SCHEDULE_SHA), [])
        assert len(combined) == len(evidence["combined_oof"]) == 1871
        assert {r["event_id"] for r in schedule} == set(audit)
        assert Counter(k[:4] for k in audit) == {"2023": 272, "2024": 272, "2025": 272}
        calibration = json.loads(adapter._read(adapter.CAL))["outer_calibrations"]
        assert json.loads(adapter._read(adapter.CDF))["fit_seasons"] == [2020, 2021, 2022]
        for eid, diagnostics in audit.items():
            assert set(diagnostics) == {"residual", "integer", "cdf"}
            assert len(diagnostics["cdf"]) == 3
            assert calibration[combined[eid]["season"]]["max_season"] < int(eid[:4])
        for game in schedule:
            source = combined[game["event_id"]]
            assert float(source["home_margin"]) == game["home_score"] - game["away_score"]
            assert float(source["total_points"]) == game["home_score"] + game["away_score"]


    def test_conditional_winner_and_point_have_separate_measures(self):
        point = adapter._point(np.array([-1, 0, 1]), np.array([.3, .1, .6]))
        self.assertAlmostEqual(point["p"], 2/3)
        self.assertAlmostEqual(point["margin"], .3)
        assert point["total"] is None
        assert {"ats", "total"} == set(adapter.SETTLEMENT_HELD)
