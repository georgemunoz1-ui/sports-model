"""Synthetic transport tests. Never calls the exchange."""
from unittest import TestCase
from unittest.mock import Mock,patch
from . import kalshi_depth as k


class Kalshi(TestCase):
    def setUp(self):
        self.market = dict(ticker="KXNFLGAME-26DEC21-ABC",event_ticker="KXNFLGAME-26DEC21",
                           market_type="binary",status="active",open_time="2026-12-19T12:00Z",
                           close_time="2026-12-22T12:00Z",rules_primary="Synthetic rules")
        self.book = dict(orderbook_fp=dict(yes_dollars=[["0.4100","22.00"],["0.4200","5.00"]],
                                           no_dollars=[["0.5400","7.00"]]))

    def run_probe(self,status=200,**options):
        def response(body):
            r = Mock(status=status)
            r.getheader.return_value="application/json"
            r.read.return_value=k.encode(body)
            return r
        with patch.object(k,"_utc",return_value="2026-12-21T11:00Z"), \
                patch.object(k.http.client,"HTTPSConnection") as c:
            c.return_value.getresponse.side_effect=[response(dict(markets=[self.market])),response(self.book)]
            result = k.probe(series="KXNFLGAME",**options)
            for call in c.return_value.request.call_args_list:
                self.assertEqual(call.args[0],"GET")
            return result

    def test_prices_and_sizes(self):
        self.assertEqual(k.complementary_asks(self.book),
                         {"yes":("0.4600","7.00"),"no":("0.5800","5.00")})
        result = self.run_probe()
        self.assertTrue(result["two_sided"])
        self.assertFalse(result["executable"] or result["certified_calibration_eligible"])
        self.assertIsNone(result["expires_at"])
        self.assertNotIn(b"Synthetic rules",k.encode(result))
        self.assertNotIn(b"0.4600",k.encode(result))

    def test_no_retries_or_postclose(self):
        for status in (302,403,429):
            result = self.run_probe(status)
            self.assertEqual(result["reason"],"HTTP_"+str(status))
            self.assertEqual(len(result["requests"]),1)
        self.market["close_time"]="2026-12-21T11:00Z"
        self.assertEqual(self.run_probe()["reason"],"MARKET_CLOSED")

    def test_invalid_book(self):
        for levels in ([],[["0.60","1"]],[["0.34","0"]],[["NaN","5"]],[[.32,35]]):
            self.book["orderbook_fp"]["no_dollars"]=levels
            self.assertFalse(self.run_probe()["two_sided"])

    def test_multileg_and_non_sport(self):
        self.assertEqual(k.probe(series="KXOTHER")["requests"],[])
        self.market["mve_selected_legs"]=[{"ticker":"OTHER"}]
        self.assertEqual(self.run_probe()["reason"],"MULTILEG_OR_WRONG_SERIES")

    def test_ticker_injection(self):
        self.assertEqual(k.probe(ticker="../unsafe")["requests"],[])

    def test_targeted_event_is_exact(self):
        self.assertFalse(self.run_probe(event="KXNFLGAME-26DEC21BBB")["two_sided"])
        self.assertTrue(self.run_probe(event=self.market["event_ticker"])["two_sided"])
        self.assertEqual(self.run_probe(event="KXNFLGAME-../")["requests"],[])
