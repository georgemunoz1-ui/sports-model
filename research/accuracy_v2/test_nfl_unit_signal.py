import json
import os
import unittest
from unittest.mock import patch

from . import nfl_unit_signal as signal


def schedule():
    rows = []
    for year in range(2019, 2025):
        home = "OAK" if year == 2019 else "LV"
        for week in range(1,17):
            rows.append(dict(game_id=f"{year}_{week:02d}_SEA_{home}",
                             season=year, week=week, arm="qb", p_home=.45+.01*week,
                             pred_margin=1., pred_total=45., total_points=44.,
                             home_margin=2 if (year+week)%3 else -4))
    return rows


class TestNFLUnitSignal(unittest.TestCase):
    def test_prior_weeks_only(self):
        rows = schedule()
        before = signal.features(rows)
        rows[16]["home_margin"] += 10
        after = signal.features(rows[::-1])
        self.assertEqual(before[0]["game_id"], "2020_01_SEA_LV")
        self.assertEqual(before[0]["x"], after[0]["x"])
        self.assertNotEqual(before[1]["x"], after[1]["x"])
        self.assertEqual(before[16]["x"], after[16]["x"])
        with self.assertRaises(ValueError):
            signal.features(rows+[rows[0]])
        with self.assertRaises(ValueError):
            signal.features(rows[3:])

    def test_selection_precedes_test(self):
        rows = signal.features(schedule())
        first, fit = signal._fold(rows, 2023)
        changed = [dict(r, outcome=0 if r["season"]>=2023 else r["outcome"],
                        market_prob=.99) for r in rows]
        second, alt = signal._fold(changed, 2023)
        self.assertEqual(fit, alt)
        self.assertEqual([r["shadow"] for r in first], [r["shadow"] for r in second])
        self.assertEqual(fit["prior_decisions"], 48)
        with self.assertRaises(ValueError):
            signal._predict(rows, first, 1.)

    def test_no_increment_retains_qb_offset(self):
        rows = [dict(r, x=[0.]*9) for r in signal.features(schedule())]
        pred, _ = signal._predict(rows[:16], rows[16:], 1.)
        for r,p in zip(rows[16:], pred, strict=True):
            self.assertAlmostEqual(r["native"], p)

    def test_guard(self):
        with patch.dict(os.environ, GITHUB_ACTIONS="false"):
            with self.assertRaises(RuntimeError):
                signal.report()

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS") == "true", "Hosted historical evaluation only")
    def test_archive(self):
        result = signal.report()
        pooled = result["pooled"]
        self.assertFalse(result["action_authority"])
        self.assertEqual(pooled["n"], 815)
        self.assertEqual(len(result["ties"]), 1)
        self.assertEqual(round(pooled["native"]["brier"], 5), .22189)
        self.assertEqual(round(pooled["archive"]["brier"], 5), .21021)
        print("NFL_UNIT_SIGNAL", json.dumps(result, allow_nan=False), flush=True)
