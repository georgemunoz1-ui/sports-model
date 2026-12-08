"""Source coverage, native control identity, absent heads and line admissibility."""
from collections import Counter
from datetime import datetime
import unittest

from pipelines.cards.close_benchmark_source import CFB_MODELS
from research import form_matchup_cfb as adapter


class CollegeFootballArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.games = adapter.load()

    def test_all_scheduled_subdivisions_survive_missing_controls(self):
        sample = [r for r in self.games if r["season"] == "2026"]
        self.assertEqual(Counter(r["scope"] for r in sample), {
            "fbs/fbs":388, "fbs/fcs":122, "ESPN_FCS_GROUP_SUPPLEMENT":420})
        self.assertTrue(all(not r["models"] for r in sample if r["scope"] != "fbs/fbs"))
        self.assertEqual(len(set(r["event_id"] for r in self.games)),len(self.games))
        self.assertTrue(all(datetime.fromisoformat(r["history_before_utc"]) < datetime.fromisoformat(r["start_utc"])
                            for r in self.games))

    def test_exact_parents_and_supported_heads(self):
        game=next(r for r in self.games if r["event_id"]=="CFB:401754528")
        self.assertAlmostEqual(game["models"][CFB_MODELS[0]]["p"],0.7278506987739036)
        self.assertIsNone(game["models"][CFB_MODELS[0]]["total"])
        self.assertAlmostEqual(game["models"][CFB_MODELS[2]]["total"],57.61499427166226)
        self.assertIsNone(game["models"][adapter.FIXED_ID]["p"])
        self.assertAlmostEqual(game["models"][adapter.FIXED_ID]["margin"],9.987881250774848)

    def test_uncertified_integer_handicaps_are_retained_separately(self):
        self.assertTrue(any("recorded_home_spread" in r for r in self.games))
        self.assertTrue(all(r["home_spread"] is None for r in self.games if "recorded_home_spread" in r))
        self.assertFalse(any(r["home_spread"] is not None and float(r["home_spread"]).is_integer()
                             for r in self.games))
