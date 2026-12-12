import unittest

from research import form_matchup_nba_prices as prices


class NBAOddsSourceTest(unittest.TestCase):
    def setUp(self):
        self.event = dict(event_id="1", sport="Basketball", league="NBA", league_slug="usa-nba",
                          season="2025-26", kickoff_utc="2025-12-17T01:00:00Z",
                          home_team="H", away_team="V", home_score="110", away_score="102", result="home")
        self.quote = dict(self.event, bookmaker="DraftKings", market="ML", line="", price_draw="",
                          price_home="1.700", price_away="2.125", price_over="", price_under="")
        self.bridge = dict(odds_api_event="1", espn_event="NBA:23", crosswalk="MATCHED",
                           utc=self.event["kickoff_utc"], home="H", away="V", final_home="110", final_away="102")

    def test_verbatim_odds_and_exact_market(self):
        extra = [dict(self.quote, bookmaker="Other"), dict(self.quote, market="Spread"), dict(self.quote, league="NHL")]
        out = prices._extract([self.event], extra + [self.quote], [self.bridge])
        self.assertEqual(out.decode().splitlines()[1:], ["NBA:23,1,1.700,2.125"])
        unmatched = dict(self.bridge, espn_event="", crosswalk="NO_UNIQUE_EXACT_TEAM_START")
        self.assertEqual(len(prices._extract([self.event], [self.quote], [unmatched]).splitlines()), 1)

    def test_malformed_ambiguous_or_disputed_rows_rejected(self):
        for change in ({"home_team": "V"}, {"kickoff_utc": "2025-12-17T01:01:00Z"},
                       {"home_score": "111"}, {"price_draw": "4.0"}, {"line": "1"},
                       {"price_away": "NaN"}, {"price_home": "1.0"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                prices._extract([self.event], [dict(self.quote, **change)], [self.bridge])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            prices._extract([self.event], [self.quote] * 2, [self.bridge])
        with self.assertRaisesRegex(ValueError, "disagree"):
            prices._extract([self.event], [self.quote], [dict(self.bridge, utc="later")])

    def test_pinned_lookup_census_and_exact_sides(self):
        table = prices.load_moneylines()
        self.assertEqual(len(table), 856)
        self.assertEqual(table["NBA:401810219"], {"home_ml_decimal": 1.617, "away_ml_decimal": 2.36})
