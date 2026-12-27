import json

import unittest

from research.form_matchup_reporting import ARMS, summarize


def event(event_id="game1", **kwargs):
    row = dict(event_id=event_id, date="2025-02-02", home="H", away="A", home_score=107,
               away_score=100, home_ml=140, away_ml=-160, home_spread=5, total_line=208,
               preds={arm: dict(p=.75 if arm == "combined" else .5,
                                margin=-5 if arm == "baseline" else -4,
                                total=207 if arm == "combined" else 208) for arm in ARMS})
    row.update(kwargs)
    return row


class FormMatchupReportingTests(unittest.TestCase):
    def test_exact_lines_correct_orientation_and_price_groups(self):
        q = event(home_spread_odds=100, away_spread_odds=-120, over_odds=-105, under_odds=-115)
        out = summarize([q, event("b", home_score=100, away_score=100,
                                  home_ml=None, home_spread=None, total_line=200)], "NBA")
        assert out["ties"] == out["decisive_winners"] == 1
        assert out["arms"]["baseline"]["ats"]["pass"] == 1
        assert out["arms"]["combined"]["ats"]["win"] == out["arms"]["combined"]["ats"]["missing"] == 1
        assert out["arms"]["combined"]["total"] == dict(win=1, push=1, loss=0, missing=0, **{"pass": 0})
        assert out["arms"]["combined"]["brier"] == .25 ** 2
        assert out["paired_change_vs_baseline"]["brier"]["delta"] == .25 ** 2 - .5 ** 2
        assert out["paired_change_vs_baseline"]["brier"]["descriptive_95"] is None
        assert out["moneyline_price_bands"]["missing_or_invalid"] == 1
        band = out["moneyline_price_bands"]["bands"]["MODERATE_FAVORITE"]
        assert band["arms"]["combined"]["picks"]["MARKET_UNDERDOG"]["win"] == 1
        assert band["arms"]["baseline"]["picks"]["MODEL_PASS"]["pass"] == 1
        self.assertAlmostEqual(band["no_vig_brier"], (1 - (1 / 2.4) / (1 / 2.4 + 160 / 260)) ** 2)
        assert out["line_bands"]["ats"]["(3, 7]"]["arms"]["combined"]["win"] == 1
        assert out["selected_side_price_bands"]["ats"]["combined"]["EVEN_OR_PLUS"]["win"] == 1
        assert out["selected_side_price_bands"]["total"]["combined"]["-120_TO_BELOW_-110"]["win"] == 1
        assert out["selected_side_price_bands"]["total"]["combined"]["MISSING_OR_INVALID_PAIR"]["push"] == 1


    def test_admission_and_empty_coverage(self):
        assert summarize([], "NFL")["arms"]["baseline"]["brier"] is None
        json.dumps(summarize([event(home_ml=10, away_ml=-110)], "NFL"), allow_nan=False)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            summarize([event(), event()], "nba")
        with self.assertRaisesRegex(ValueError, "paired arms"):
            summarize([event(preds={})], "nba")
        with self.assertRaisesRegex(ValueError, "prediction"):
            row = event()
            row["preds"]["form"]["p"] = float("nan")
            summarize([row], "nba")

    def test_price_band_boundaries_pickem_pass_and_invalid_decimal(self):
        cases = [
            (105, "EVEN_OR_PLUS"), (-100, "EVEN_OR_PLUS"), (100, "EVEN_OR_PLUS"),
            (-101, "-110_TO_BELOW_EVEN"), (-110, "-110_TO_BELOW_EVEN"),
            (-111, "-120_TO_BELOW_-110"), (-120, "-120_TO_BELOW_-110"),
            (-121, "BELOW_-120"), (1.91, "MISSING_OR_INVALID_PAIR"),
            (None, "MISSING_OR_INVALID_PAIR"),
        ]
        for home_price, label in cases:
            with self.subTest(price=home_price):
                game = event(home_ml=100, away_ml=-100, home_spread_odds=home_price,
                             away_spread_odds=-140, total_line=None)
                out = summarize([game], "nfl")
                groups = out["selected_side_price_bands"]
                self.assertEqual(groups["ats"]["combined"], {label: {"win": 1, "push": 0, "loss": 0}})
                self.assertEqual(groups["ats"]["baseline"], {})
                self.assertEqual(groups["total"]["combined"], {})
                picks = out["moneyline_price_bands"]["bands"]["NEAR_PICKEM"]["arms"]["combined"]["picks"]
                self.assertEqual(picks["MARKET_PICKEM"]["win"], 1)


    def test_original_decimal_prices_preserve_precision_and_reject_mixed_pairs(self):
        game = event(home_ml=None, away_ml=None, home_ml_decimal=2.25, away_ml_decimal=1.71,
                     home_spread_odds_decimal=210 / 110, away_spread_odds_decimal=1.87,
                     over_odds_decimal=1.9, under_odds_decimal=(210.1 / 110.1))
        def combined_band(overrides, market):
            out = summarize([dict(game, **overrides)], "nba")
            return next(iter(out["selected_side_price_bands"][market]["combined"]))

        self.assertEqual(combined_band({}, "ats"), "-110_TO_BELOW_EVEN")
        self.assertEqual(combined_band({}, "total"), "-120_TO_BELOW_-110")
        self.assertEqual(combined_band({"under_odds_decimal": 220 / 120}, "total"), "-120_TO_BELOW_-110")
        self.assertEqual(combined_band({"under_odds_decimal": 220.1 / 120.1}, "total"), "BELOW_-120")
        self.assertEqual(combined_band({"home_spread_odds": -110}, "ats"), "MISSING_OR_INVALID_PAIR")
        self.assertEqual(combined_band({"home_spread_odds_decimal": None}, "ats"), "MISSING_OR_INVALID_PAIR")
        bands = summarize([game], "nba")["moneyline_price_bands"]["bands"]
        expected = (1 - (1 / 2.25) / (1 / 2.25 + 1 / 1.71)) ** 2
        self.assertAlmostEqual(bands["MODERATE_FAVORITE"]["no_vig_brier"], expected)
        for dec, band in ((235 / 135, "NEAR_PICKEM"), (235.1 / 135.1, "MODERATE_FAVORITE"),
                          (350 / 250, "MODERATE_FAVORITE"), (350.1 / 250.1, "HEAVY_FAVORITE")):
            out = summarize([dict(game, home_ml_decimal=dec, away_ml_decimal=2.)], "nba")
            self.assertIn(band, out["moneyline_price_bands"]["bands"])
        pickem = summarize([dict(game, home_ml_decimal=1.91, away_ml_decimal=1.91)], "nba")
        group = pickem["moneyline_price_bands"]["bands"]["NEAR_PICKEM"]
        self.assertEqual(group["arms"]["combined"]["picks"]["MARKET_PICKEM"]["win"], 1)
