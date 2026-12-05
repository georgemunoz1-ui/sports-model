import unittest

from scripts.card_favorites import favorite_cells, verify_mls_draw_frequencies


class CardFavoritesTest(unittest.TestCase):
    def setUp(self):
        self.row = {"home_team": "Buffalo", "away_team": "Toledo"}

    def test_separate_binary_favorites_in_all_binary_products(self):
        for league in ("cfb", "nba", "nhl", "nfl", "mlb", "wnba"):
            with self.subTest(league=league):
                row = dict(self.row, model_winner="Toledo", model_p=.551, sim_p=.492)
                suffix = " (decisive games)" if league == "nfl" else ""
                self.assertEqual(favorite_cells(league, row, None, True),
                                 ("Toledo 55.1%" + suffix, "Buffalo 50.8%" + suffix))

    def test_mlb_selected_monte_carlo_head_has_no_independent_analytic_estimator(self):
        row = dict(self.row, model_winner="Toledo", model_p=.551, sim_p=.551,
                   probability_estimator="MONTE_CARLO_ONLY", diagnostics={"sim_home_win": .449,
                                                                          "analytic_home_win": .72})
        self.assertEqual(favorite_cells("mlb", row, None, True),
                         ("Toledo 55.1% (simulation-based model)", "Toledo 55.1%"))

    def test_either_cbb_favorite_can_be_away_and_rounding_is_after_ranking(self):
        for hp, sim_hp, expected in [
            (.516, .492, ("Buffalo 51.6%", "Toledo 50.8%")),
            (.455, .5001, ("Toledo 54.5%", "Buffalo 50.0%")),
            (.5, .5, ("Buffalo / Toledo tied at 50.0% each",) * 2),
        ]:
            with self.subTest(hp=hp):
                row = dict(self.row, p_home_win=hp, p_home_win_sim=sim_hp)
                self.assertEqual(favorite_cells("cbb", row, None, True), expected)

    def test_simulation_favorite_can_be_draw_or_joint_favorites(self):
        diagnostics = {"outcome_order": ["away", "draw", "home"],
                       "analytic_probabilities": [.34, .33, .33],
                       "simulation_probabilities": [.30, .39, .31]}
        row = dict(self.row, model_winner="Toledo", model_p=.34, sim_p=.30, diagnostics=diagnostics)
        self.assertEqual(favorite_cells("mls", row, None, True), ("Toledo 34.0%", "Draw 39.0%"))
        diagnostics["simulation_probabilities"] = [.30, .35, .35]
        self.assertEqual(favorite_cells("mls", row, None, True)[1],
                         "Draw / Buffalo tied at 35.0% each")
        with self.assertRaisesRegex(ValueError, "BINDING_MISMATCH"):
            verify_mls_draw_frequencies(row, .30, .31, .39)
        verify_mls_draw_frequencies(row, .30, .35, .35)

    def test_saved_winner_subject_and_distributions_are_checked(self):
        for patch in ({"diagnostics": {"home_win": .551}},
                      {"simulation": {"binary": {"home_win_probability": .40}}},
                      {"model_p": float("nan")}, {"sim_p": True},
                      {"model_winner": "Another team"}, {"model_p": .49}):
            row = dict(self.row, model_winner="Toledo", model_p=.551, sim_p=.49)
            row.update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                favorite_cells("cfb", row, None, True)
        for analytic, order in [([.4, .4, .3], ["away", "draw", "home"]),
                                ([.4, .4, .2], ["home", "draw", "away"]),
                                ([.4, True, 0], ["away", "draw", "home"]),
                                ([.4, .59, .01], ["away", "draw", "home"])]:
            row = dict(self.row, model_winner="Toledo", diagnostics={
                "outcome_order": order, "analytic_probabilities": analytic})
            with self.subTest(analytic=analytic), self.assertRaises(ValueError):
                favorite_cells("mls", row, None, True)

    def test_unavailable_scopes_never_invent_an_outcome(self):
        self.assertEqual(favorite_cells("cbb", {}, None, False), ("Unavailable (unverified forecast)",) * 2)
        row = dict(self.row, model_winner="Toledo", model_p=.42, sim_p=.39)
        self.assertEqual(favorite_cells("mls", row, None, True),
                         ("Unavailable (three-way probabilities missing)",) * 2)
        row["diagnostics"] = {"outcome_order": ["away", "draw", "home"],
                              "analytic_probabilities": [.42, .38, .20]}
        self.assertEqual(favorite_cells("mls", row, None, True),
                         ("Toledo 42.0%", "Unavailable (three-way probabilities missing)"))
        verify_mls_draw_frequencies(row, .39, .34, .27)
