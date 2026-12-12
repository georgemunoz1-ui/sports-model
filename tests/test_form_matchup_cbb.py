"""The retrospective uses the original three CBB cards and excludes the reserved holdout."""
from collections import Counter
import unittest

from research import form_matchup_cbb as adapter


class CollegeBasketballArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.games = adapter.load()

    def test_eval_slate_schedule_and_three_original_cards(self):
        sample = [g for g in self.games if g["season"] == "2026-27"]
        self.assertEqual(len(sample),1460)
        self.assertEqual(Counter(g["date"] for g in sample if g["base_p"] is not None),
                         {"2026-11-23":27,"2026-12-03":22,"2026-12-04":17})
        self.assertLess(max(g["date"] for g in sample),"2026-12-05")
        self.assertEqual(sum(g["season"]=="2025-26" and g["base_p"] is not None for g in self.games),5747)

    def test_distinct_forecast_and_market_contracts(self):
        g=next(r for r in self.games if r["event_id"]=="CBB:401921700")
        self.assertAlmostEqual(g["base_margin"],0.13848060860044598)
        self.assertEqual((g["home"],g["away"]),("2166","2460"))
        self.assertGreater(g["home_rate"],0)
        self.assertEqual(g["home_spread"],-5.5)
        sample=[g for g in self.games if g["season"]=="2026-27" and g["base_p"] is not None]
        self.assertEqual(sum(g["home_ml"] is not None and g["away_ml"] is not None for g in sample),60)
        self.assertEqual(sum(g["total_line"] is not None for g in sample),64)
