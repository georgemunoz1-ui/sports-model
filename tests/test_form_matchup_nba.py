"""Validate data lineage, history coverage and quote orientation without fitting."""
from collections import Counter
import unittest

from research import form_matchup_nba as nba


class NbaFormInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = nba.load()
        cls.games = {r["event_id"]: r for r in cls.rows}

    def test_complete_schedule_including_history_and_two_invalid_boxes(self):
        self.assertEqual(3690, len(self.games))
        self.assertEqual(Counter(r["season"] for r in self.rows),
                         {"2023-24": 1230, "2024-25": 1230, "2025-26": 1230})
        appearances = Counter((r["season"], r[side]) for r in self.rows for side in ("home", "away"))
        self.assertEqual(set(appearances.values()), {82})
        self.assertEqual(len(appearances), 90)
        absent = {eid for eid, r in self.games.items() if r["home_rate"] is None or r["away_rate"] is None}
        self.assertEqual(absent, {"NBA:401704652", "NBA:401810169"})
        for eid in absent:
            self.assertTrue(all(self.games[eid][k] is None for k in
                                ("base_p", "base_margin", "base_total", "home_rate", "away_rate")))
        self.assertEqual(sum(r["base_p"] is not None for r in self.rows), 2458)

    def test_ratings_and_all_three_controls_are_bound_to_the_same_game(self):
        boston = self.games["NBA:401704627"]
        self.assertEqual((boston["date"], boston["home"], boston["away"]),
                         ("2024-10-22", "Boston Celtics", "New York Knicks"))
        self.assertAlmostEqual(boston["home_rate"], 13200 / 91.78)
        self.assertAlmostEqual(boston["away_rate"], 10900 / 91.78)
        self.assertEqual((boston["base_p"], boston["base_margin"], boston["base_total"]),
                         (.7125386825615853, 6.914369899102452, 222.8815255224197))
        self.assertIsNone(boston["home_ml_decimal"])

    def test_book_lines_and_prices_retain_original_sides_and_units(self):
        pacers = self.games["NBA:401810219"]
        self.assertEqual(pacers["start_utc"], "2025-12-09T00:00:00+00:00")
        self.assertEqual(pacers["history_before_utc"], "2025-12-07T00:00:00+00:00")
        self.assertEqual((pacers["home_spread"], pacers["total_line"]), (-3.5, 231.5))
        self.assertEqual((pacers["home_spread_odds_decimal"], pacers["away_spread_odds_decimal"],
                          pacers["over_odds_decimal"], pacers["under_odds_decimal"]),
                         (1.87, 1.952, 1.87, 1.926))
        self.assertIsNone(pacers["home_spread_odds"])
        self.assertEqual(sum(r["home_spread"] is not None for r in self.rows), 857)
        self.assertEqual(sum(r["total_line"] is not None for r in self.rows), 857)
