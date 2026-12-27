import csv
import gzip
from pathlib import Path
import unittest

from research import form_matchup_goal_prices as prices
from research import form_matchup_goal_sports as source
from research import form_matchup_nhl as adapter


class NHLArchiveTests(unittest.TestCase):
    def test_all_pins_history_and_horizon(self):
        for path, checksum in adapter.SOURCES.items():
            source.read_pinned(source.ROOT / path, checksum)
        rows = source.schedule((source.SOURCE / "nhl_oct07_history.csv.gz").read_bytes())
        self.assertEqual(len(rows), 7428)
        self.assertTrue(all(r["home_score"] != r["away_score"] for r in rows))
        test = {r["event_id"] for r in rows if r["season"] == 2026}
        self.assertEqual(len(test), 1312)
        with gzip.open(source.SOURCE / "nhl_quoted_events.csv.gz", "rt") as f:
            markets = list(csv.DictReader(f))
        self.assertEqual(len(markets), 841)
        self.assertTrue(all(r["event_id"] in test for r in markets))
        self.assertEqual(sum(bool(r["home_spread"]) for r in markets), 506)
        self.assertEqual(sum(bool(r["total_line"]) for r in markets), 522)

    def test_shootout_orientation_rejects_inconsistent_finals(self):
        e = {"home_score":"2","away_score":"2","shootout":"True","result":"away"}
        self.assertEqual(prices._so_final(e), (2,3))
        with self.assertRaises(ValueError):
            prices._so_final(dict(e, home_score="3"))
        with self.assertRaises(ValueError):
            prices._so_final(dict(e, shootout="False"))
