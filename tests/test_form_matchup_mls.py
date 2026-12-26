import csv
import gzip
import unittest

from research import form_matchup_goal_prices as prices
from research import form_matchup_goal_sports as source
from research import form_matchup_mls as adapter


class MLSArchiveTests(unittest.TestCase):
    def test_regulation_draws_and_market_identity(self):
        for path, checksum in adapter.SOURCES.items():
            source.read_pinned(source.ROOT / path, checksum)
        rows = source.schedule((source.SOURCE / "mls_oct07_history.csv.gz").read_bytes())
        eligible = {r["event_id"]: r for r in rows if r["season"] == 2026}
        self.assertEqual(len(eligible), 405)
        self.assertGreater(sum(r["home_score"] == r["away_score"] for r in eligible.values()), 0)
        with gzip.open(source.SOURCE / "mls_quoted_events.csv.gz", "rt") as fh:
            odds = list(csv.DictReader(fh))
        self.assertEqual(len(odds), 400)
        self.assertTrue(all(r["event_id"] in eligible and all(float(r[k])>1 for k in
                        ("home_ml_decimal","draw_ml_decimal","away_ml_decimal")) for r in odds))
        self.assertTrue(all(not r["total_line"] and not r["home_spread"] for r in odds))

    def test_incomplete_three_way_quote_and_mismatched_kickoff(self):
        game = dict(event_id="MLS:1",season=2026, home_team="Nashville SC", away_team="LAFC",
                    start_time_utc="2026-06-01T21:00:00+00:00",home_score=1,away_score=1)
        q = dict(Country="USA",League="MLS",Season="2026",Home="Nashville SC",Away="Los Angeles FC",
                 Date="01/06/2026",Time="22:00",HG="1",AG="1",Res="D",B365CH="2.0",B365CD="3.11",B365CA="3.5")
        rows, _ = prices.soccer([q],[game])
        self.assertEqual(rows[0]["draw_ml_decimal"],"3.11")
        self.assertEqual(prices.soccer([dict(q,B365CD="")],[game])[0], [])
        self.assertEqual(prices.soccer([dict(q,Time="21:00")],[game])[0], [])
        with self.assertRaises(ValueError):
            prices.soccer([q,q],[game])
