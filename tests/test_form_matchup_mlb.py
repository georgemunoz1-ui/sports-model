import unittest

from research import form_matchup_mlb as m


class MLBFormStudyTests(unittest.TestCase):
    def test_source_census_and_market_firewall(self):
        rows=m.load()
        self.assertEqual(len(rows), 1490)
        self.assertEqual(len({r["event_id"] for r in rows}),len(rows))
        self.assertEqual(sum(r["base_p"] is not None for r in rows),1474)
        self.assertTrue(all(r["models"][m.P4]["p"] is None for r in rows if r["date"] < "2026-06-29"))
        self.assertTrue(all(r["home_spread"] is None and r["total_line"] is None for r in rows))
        self.assertTrue(any(r["home_ml"] and r["away_ml"] for r in rows))

    def test_doubleheader_dates_and_restarted_game(self):
        rows = m.load()
        pair = [x for x in rows if x["date"]=="2026-07-19" and x["home"]=="New York Yankees"]
        self.assertEqual(len(pair),2)
        self.assertNotEqual(pair[0]["start_utc"],pair[1]["start_utc"])
        self.assertEqual(pair[0]["history_before_utc"],pair[1]["history_before_utc"])
        self.assertTrue(all(x["home_ml"] is None for x in pair))
        resumed=next(x for x in rows if x["event_id"]=="MLB:824912")
        self.assertEqual(resumed["date"],"2026-06-17")
        self.assertIsNone(resumed["base_p"])
