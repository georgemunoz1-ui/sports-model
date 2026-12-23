"""Synthetic fixtures only."""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import math
import unittest

from .ratings import Benchmark, Game, _predict, price_margin, walk_forward


def clock(hr):
    return datetime(2020, 1, 1, tzinfo=timezone.utc) + timedelta(hours=hr)


def game(key, hr, home="A", away="B", margin=3):
    return Game(key, home, away, clock(hr), clock(hr + 3),
                20 + margin, 20, "d"*64, True)


def pair(g, hr):
    q = Benchmark(g.event_id, g.home, g.away, g.start, clock(hr), clock(hr - 1),
                  "ML", 0, 1.5, 3.0, 0.6, 0.1, "frozen", "test", "a"*64,
                  "b"*64, "FULL_GAME_OT_PUSH_REFUND", g.neutral)
    return q, replace(q, market="ATS", home_spread=-3)


SCALES = dict(prior_sd=5, noise_sd=7, home_sd=2)


class RatingsTests(unittest.TestCase):
    def setUp(self):
        self.history = [game("train", 0)]
        self.test = game("test", 40)
        self.pair = pair(self.test, 35)

    def run_fold(self, history=None, test=None, prices=None):
        return walk_forward(self.history if history is None else history,
                            [self.test] if test is None else test,
                            self.pair if prices is None else prices, **SCALES)

    def test_opponent_signs_cross_link_and_full_covariance(self):
        train = [game("a", 0, "A", "C", 8), game("b", 5, "C", "B", -5)]
        mean, _ = _predict(train, self.test, 1000, 1, 1)
        self.assertAlmostEqual(mean, 3, places=4)
        reverse, _ = _predict(train, game("r", 40, "B", "A"), 1000, 1, 1)
        self.assertAlmostEqual(reverse, -mean)
        mean, sd = _predict(self.history, self.test, 1, 1, 1)
        self.assertAlmostEqual(mean, 2)
        self.assertAlmostEqual(sd, math.sqrt(1 + 2/3))

    def test_continuous_ml_pickem_and_ats(self):
        p = price_margin(7, 7, -7, integer_scores=False)
        self.assertAlmostEqual(p.ml.home_win, 0.841344746, places=8)
        self.assertAlmostEqual(p.ml.away_win, 0.158655254, places=8)
        self.assertEqual(p.ats.home_win, 0.5)
        pick = price_margin(7, 7, 0, integer_scores=False)
        self.assertEqual(p.ml, pick.ml)
        self.assertEqual(pick.ml, pick.ats)

    def test_pushes_match_neighboring_half_lines(self):
        p = price_margin(4, 7, -3)
        self.assertGreater(p.ml.push, 0)
        self.assertGreater(p.ats.push, 0)
        self.assertEqual(p.ml, price_margin(4, 7, 0).ats)
        self.assertAlmostEqual(p.ats.home_win + p.ats.push,
                               price_margin(4, 7, -2.5).ats.home_win)
        self.assertEqual(p.ats.home_win, price_margin(4, 7, -3.5).ats.home_win)
        self.assertEqual(price_margin(4, 7, -3.5).ats.push, 0)
        for bad in (math.nan, math.inf, -1, 0):
            with self.assertRaises(ValueError):
                price_margin(2, bad, 3)
        with self.assertRaises(ValueError):
            price_margin(2, 7, -3.25)

    def test_refunds_and_paired_brier(self):
        ats, ml = self.run_fold()
        self.assertEqual(ml.outcome, "HOME")
        self.assertAlmostEqual(ml.market_brier, 1/9)
        self.assertAlmostEqual(ml.incumbent_brier, 1/9)
        self.assertEqual(ats.outcome, "REFUND")
        for v in (ats.challenger_brier, ats.market_brier, ats.incumbent_brier):
            self.assertIsNone(v)
        ats_tie, tie = self.run_fold(test=[replace(self.test, home_score=20)])
        self.assertEqual(tie.outcome, "REFUND")
        self.assertEqual(ats_tie.outcome, "AWAY")
        self.assertAlmostEqual(ats_tie.market_brier, 4/9)
        self.assertEqual(tie.input_sha256, ml.input_sha256)
        self.assertNotEqual(tie.settlement_sha256, ml.settlement_sha256)
        self.assertEqual(tie.prediction, ml.prediction)
        with self.assertRaises(FrozenInstanceError):
            tie.market_brier = 0

    def test_future_and_exact_cutoff_settlements_do_not_change_predictions(self):
        history = [game("later", 50), game("at", 32), *self.history]
        self.assertEqual(self.run_fold(history), self.run_fold())
        t2 = game("second", 90)
        two = self.run_fold(history, [t2, self.test], [*pair(t2, 80), *self.pair])
        self.assertEqual([v.train_count for v in two], [1, 1, 3, 3])
        self.assertEqual(two, self.run_fold(history[::-1], [self.test, t2],
                                            [*self.pair, *pair(t2, 80)]))

    def test_malformed_splits_and_contracts_fail(self):
        for h in ([], [self.test], [game("duplicate", 40)], self.history*2,
                  [game("at", 32)], [{"stratum": "all", "n": 368}]):
            with self.assertRaises(ValueError):
                self.run_fold(history=h)
        ml, ats = self.pair
        for qs in ([ml], [ml, ml], [ml, replace(ats, home="X")],
                   [ml, replace(ats, issued_at=clock(36))], [ml, replace(ats, neutral=False)]):
            with self.assertRaises(ValueError):
                self.run_fold(prices=qs)
        for bad in (dict(incumbent_push=1), dict(home_spread=-3), dict(home_decimal=math.inf),
                    dict(observed_at=ml.issued_at), dict(start=ml.issued_at), dict(quote_sha256=""),
                    dict(start=datetime(2020, 1, 1)), dict(settlement="REGULATION")):
            with self.assertRaises(ValueError):
                replace(ml, **bad)

    def test_market_blind_and_receipt_sensitive(self):
        ml, ats = self.pair
        changed = replace(ml, home_decimal=4, quote_sha256="1"*64)
        first = self.run_fold()[1]
        next_run = self.run_fold(prices=[changed, ats])[1]
        self.assertEqual(first.prediction, next_run.prediction)
        self.assertNotEqual(first.input_sha256, next_run.input_sha256)
        self.assertNotEqual(first.market_brier, next_run.market_brier)
