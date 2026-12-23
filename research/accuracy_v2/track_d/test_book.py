"""Synthetic WS v2 frame regressions. No exchange connection."""
from dataclasses import asdict, replace
import unittest

from .book import KalshiOrderBookShadow, MicrostructureSignal


def frame(n, ticker="A", *, snap=False, **kw):
    msg = dict(market_ticker=ticker, market_id="id-" + ticker, clock=n)
    if snap:
        msg.update(yes_dollars_fp=[["0.5400", "100.00"]], no_dollars_fp=[["0.44", "100"]])
    else:
        msg.update(side="yes", price_dollars="0.54", delta_fp="5.00", ts_ms=900 + n)
    msg.update(kw)
    return dict(type="orderbook_snapshot" if snap else "orderbook_delta",
                sid=2, seq=n, sending_ts_ms=1000+n, msg=msg)


class BookTest(unittest.TestCase):
    def setUp(self):
        self.book = KalshiOrderBookShadow(2, {"A": "id-A"}, issued_ms=2000, levels=2)

    def feed(self, n, ticker="A", **kw):
        return self.book.apply(frame(n, ticker, **kw), observed_ms=1500)

    def blocked(self, sig):
        self.assertTrue(sig.resync_required)
        self.assertTrue(sig.toxicity_veto)
        self.assertIsNone(sig.mid_yes)
        self.assertIsNone(sig.quote_impact)
        self.assertIsNone(sig.mlofi)

    def test_gap_latches_until_new_snapshot(self):
        self.assertAlmostEqual(self.feed(100, snap=True).spread_yes, .02)
        self.assertAlmostEqual(self.feed(101, price_dollars="0.55").mid_yes, .555)
        self.blocked(self.feed(105))
        self.blocked(self.feed(102))
        self.blocked(self.feed(103, snap=True))
        self.blocked(self.feed(106))
        self.blocked(self.feed(107, snap=True, clock=104))
        recovered = self.feed(108, snap=True)
        self.assertFalse(recovered.resync_required)
        self.assertAlmostEqual(recovered.mid_yes, .55)

    def test_interleaved_sequence_and_market_clocks(self):
        self.book = KalshiOrderBookShadow(2, {"A": "id-A", "B": "id-B"}, issued_ms=2000)
        self.blocked(self.feed(1, snap=True, clock=50))
        self.assertFalse(self.feed(2, "B", snap=True).resync_required)
        self.assertFalse(self.feed(3, clock=51).resync_required)
        self.assertFalse(self.feed(4, "B").resync_required)
        self.assertFalse(self.feed(5, clock=51).resync_required)
        self.blocked(self.feed(7, "B"))
        self.blocked(self.feed(8, "B", snap=True))
        self.blocked(self.feed(9, "B"))
        self.blocked(self.feed(10, clock=52))
        self.assertFalse(self.feed(11, snap=True, clock=53).resync_required)
        self.blocked(self.feed(12, clock=53))

    def test_level_birth_death_and_ask_sign(self):
        self.feed(1, snap=True)
        self.assertEqual(self.feed(2, price_dollars="0.51").level_flow, (0, 5))
        self.assertEqual(self.feed(3, price_dollars="0.51", delta_fp="-5").level_flow, (0, -5))
        self.assertEqual(self.feed(4, price_dollars="0.42", side="no").level_flow, (0, -5))
        removed = self.feed(5, price_dollars="0.42", side="no", delta_fp="-5")
        self.assertEqual(removed.level_flow, (0, 5))
        self.assertAlmostEqual(removed.mlofi, .025)

    def test_history_and_veto_reset(self):
        self.feed(1, snap=True)
        for i in range(2, 8):
            sig = self.feed(i, delta_fp=str(i))
        self.assertEqual(sig.quote_impact, 0)
        self.assertFalse(sig.toxicity_veto)
        self.assertIsNone(self.feed(8, snap=True).quote_impact)
        self.assertTrue(self.feed(9).toxicity_veto)
        for i in range(10, 16):
            sig = self.feed(i, delta_fp=str(i))
        self.assertIsNotNone(sig.quote_impact)
        self.blocked(self.feed(19))
        self.assertIsNone(self.feed(20, snap=True).quote_impact)
        self.assertIsNone(self.feed(21).quote_impact)

    def test_malformed_frame_never_retains_a_usable_book(self):
        bad = [
            {}, dict(frame(2), sid=3), dict(frame(2), seq=True), dict(frame(2), msg=None),
            dict(frame(2), type="fill"), dict(frame(2), sending_ts_ms=1600),
            dict(frame(2), sending_ts_ms=999), frame(2, "B"), frame(2, market_id="alien"),
            frame(2, side="unknown"), frame(2, ts_ms=1010), frame(2, delta_fp="-101"),
            frame(2, price_dollars="0.56"), frame(2, delta_fp="0"),
            frame(2, snap=True, yes_dollars_fp=[["0.41", "1"], ["0.4100", "2"]]),
            frame(2, snap=True, no_dollars_fp=[["0.41", "-3"]]),
            frame(2, snap=True, yes_dollars_fp=[], no_dollars_fp=[]),
        ]
        for val in [0, None, True, "NaN", "Infinity", "1e12", "0.00001", "1.0000", "-0.1"]:
            bad.append(frame(2, price_dollars=val))
        for msg in bad:
            with self.subTest(msg=msg):
                self.setUp()
                self.feed(1, snap=True)
                self.blocked(self.book.apply(msg, observed_ms=1500))
                self.blocked(self.feed(3))

    def test_no_lookahead_or_replayed_receipt(self):
        self.feed(1, snap=True)
        self.blocked(self.book.apply(frame(2), observed_ms=1499))
        self.blocked(self.book.apply(frame(3, snap=True), observed_ms=2000))
        self.blocked(self.book.apply(frame(4, snap=True), observed_ms=1999))
        with self.assertRaises(ValueError):
            KalshiOrderBookShadow(2, {"A": "id-A"}, issued_ms=2000, update_interval_ms=100)

    def test_no_authority(self):
        signal = self.feed(1, snap=True)
        for key in ("action_authority", "official_units", "authenticated"):
            self.assertFalse(asdict(signal)[key])
            with self.assertRaises(TypeError):
                MicrostructureSignal("invalid", **{key: True})
            with self.assertRaises(AttributeError):
                setattr(signal, key, True)
            with self.assertRaises(ValueError):
                replace(signal, **{key: True})

    def test_seal_and_versioned_wire(self):
        import json
        from hashlib import sha256

        def consume(raw, **patch):
            args = dict(schema="kalshi.ws.v2.unbatched", digest=sha256(raw).hexdigest(),
                        observed_ms=1500, sealed_ms=1600, max_age_ms=1100)
            return self.book.replay_receipt(raw, **(args | patch))

        raw = json.dumps(frame(1, snap=True)).encode()
        for patch in (dict(schema="legacy"), dict(digest="0"*64), dict(max_age_ms=20),
                      dict(observed_ms=1601)):
            self.blocked(consume(raw, **patch))
        self.blocked(consume(b'{"sid":2,' + raw[1:]))
        self.assertEqual(consume(raw).status, "SNAPSHOT")
        self.blocked(consume(json.dumps(frame(2)).encode(), sealed_ms=2000))
        self.blocked(consume(raw))
        self.blocked(self.feed(3, snap=True))
