import unittest

from research import form_matchup_nfl as nfl


class NFLFormInputsTest(unittest.TestCase):
    def setUp(self):
        self.game = dict(
            game_id="2025_01_A_B", season="2025", week="1", gameday="2025-09-07",
            gametime="13:00", game_type="REG", away_team="A", home_team="B", espn="999",
            home_score="24", away_score="24", market="spread", raw_line="3",
            side_odds="-105", opposite_odds="-115",
        )
        self.control = dict(
            game_id=self.game["game_id"], season="2025", week="1", arm="qb",
            home_margin="0", total_points="48", home_win="", p_home=".6",
            pred_margin="2", pred_total="46",
        )

    def test_history_keeps_tie_without_control_or_prices(self):
        game, = nfl._adapt([self.game], [])
        self.assertEqual((game["home_rate"], game["away_rate"]), (24, 24))
        self.assertEqual((game["home_spread"], game["home_spread_odds"]), (-3, -105))
        for field in ("base_p", "base_margin", "base_total", "home_ml", "away_ml", "total_line", "over_odds"):
            self.assertIsNone(game[field])

    def test_pair_targets_and_odds_by_side(self):
        ml = dict(self.game, market="moneyline", raw_line="", side_odds="-150", opposite_odds="+125")
        total = dict(self.game, market="total", raw_line="48.5", side_odds="-112", opposite_odds="-108")
        game, = nfl._adapt([self.game, ml, total], [self.control])
        self.assertEqual((game["base_p"], game["base_margin"], game["base_total"]), (.6, 2, 46))
        self.assertEqual((game["home_ml"], game["away_ml"], game["over_odds"], game["total_line"]), (-150, 125, -112, 48.5))
        with self.assertRaisesRegex(ValueError, "control conflicts"):
            nfl._adapt([self.game], [dict(self.control, home_margin="1")])
        with self.assertRaisesRegex(ValueError, "disagree"):
            nfl._adapt([self.game, dict(ml, home_team="C")], [self.control])

    def test_duplicates_cannot_multiply_games(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            nfl._adapt([self.game, self.game], [self.control])
        with self.assertRaisesRegex(ValueError, "DUPLICATE"):
            nfl._adapt([self.game], [self.control, self.control])
