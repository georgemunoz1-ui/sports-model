"""Regression checks on generated fixtures. No sports archive or network needed."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from research.council_lab import p0_matchup as mod, p0_walk as walk, p0_grade as grade
from research.shadow_council import lab_bridge

NOW = datetime(2026, 11, 5, 8, tzinfo=timezone.utc)


def fixture():
    prior = []
    for i, (h, a) in enumerate(permutations(range(6), 2)):
        f = mod.Fixture("NFL", str(i), str(h), str(a), False,
                        NOW - timedelta(days=18-i//5), 1+i//10)
        count = 50 + 3*h + 2*a + (i % 7)
        prior.append(mod.Final(f, 18+h*3-a+i%5, 17+a*3-h+i%3, count, count-2,
                               "offensive_plays", "espn_nfl_team_box"))
    return mod.Fixture("NFL", "target", "5", "0", False, NOW+timedelta(hours=18), 4), prior


class Matchup(unittest.TestCase):
    def setUp(self):
        self.f, self.rows = fixture()

    def test_old_law_untouched(self):
        r = self.rows
        history = {v.fixture.event: [v.fixture.home, v.fixture.away, v.x, v.y,
                                    False, v.fixture.start.isoformat()] for v in r}
        ref, _ = lab_bridge.law(history, dict(league="NFL", hid="5", aid="0", neutral=False),
                                (NOW - timedelta(days=1)).isoformat(), NOW.isoformat())
        d = mod.predict(self.f, r, NOW)
        self.assertEqual(list(map(list, zip(d["home"], d["away"], d["weights"]["Lab"]))), ref)
        self.assertEqual(tuple(d["weights"]), mod.ARMS)
        for p in d["weights"].values():
            self.assertAlmostEqual(sum(p), 1.)
            self.assertGreater(min(p), 0.)

    def test_shuffled_order(self):
        self.assertEqual(mod.predict(self.f, self.rows, NOW),
                         mod.predict(self.f, reversed(self.rows), NOW))

    def test_neutral_net_and_opponent(self):
        f = replace(self.f, neutral=True)
        a = mod._fit(self.rows, f)
        b = mod._fit(self.rows, replace(f, home=f.away, away=f.home))
        self.assertGreater(a["net"], 0)
        self.assertAlmostEqual(a["net"], -b["net"])
        self.assertAlmostEqual(a["points"], b["points"])
        c = mod._fit(self.rows, replace(f, away="4"))
        self.assertLess(c["net"], a["net"])
        for key in ("predicted_variance", "pace", "pace_delta"):
            self.assertNotAlmostEqual(a[key], c[key])

    def test_pace_moves_without_rewriting_baseline_or_net(self):
        v = mod.predict(self.f, self.rows, NOW)
        r = [replace(row, home_count=row.home_count + i % 4) for i, row in enumerate(self.rows)]
        w = mod.predict(self.f, r, NOW)
        for k in ("Lab", "mean"):
            self.assertEqual(v["weights"][k], w["weights"][k])
        for k in ("pace", "variance", "combined"):
            self.assertNotEqual(v["weights"][k], w["weights"][k])

    def test_loo_against_actual_refits(self):
        x = np.c_[np.ones(9), np.arange(9)]
        y = np.arange(9)**2
        _, residuals = mod._ridge(x, y, [0, 4], x[0], True)
        for i, err in enumerate(residuals):
            keep = np.arange(len(y)) != i
            self.assertAlmostEqual(err, y[i]-mod._ridge(x[keep], y[keep], [0, 4], x[i]))

    def test_soft_target_clamp_and_noop(self):
        d = mod.predict(self.f, self.rows, NOW)
        m, t, p = grade.distribution(d)
        base = p[0]
        pairs = list(zip(d["home"], d["away"], base))
        var = base @ (t-t@base)**2
        fit = dict(net=m@base, points=t@base, pace_delta=0, predicted_variance=var)
        neutral = mod.reweight(pairs, fit)
        np.testing.assert_allclose(neutral["weights"]["combined"], base, atol=1e-12)
        for value, expected in ((var*8, 1.5), (var/8, .65)):
            test = mod.reweight(pairs, dict(fit, predicted_variance=value))
            self.assertEqual(test["fit"]["variance_ratio_target"], expected)

    def test_predict_refuses_post_cutoff_or_same_week(self):
        row = self.rows[0]
        for meta in (dict(start=NOW), dict(start=NOW-timedelta(hours=12)),
                     dict(start=NOW+timedelta(days=1)), dict(week=4), dict(week=5)):
            r = replace(row, fixture=replace(row.fixture, **meta))
            with self.assertRaisesRegex(ValueError, "embargo"):
                mod.predict(self.f, [r]+self.rows[1:], NOW)

    def test_target_and_future_substitution(self):
        row = replace(self.rows[0], fixture=self.f)
        future = replace(row, fixture=replace(self.f, event="next", week=5,
                                              start=self.f.start+timedelta(days=6)))

        def predict(a, b):
            f, r, cutoff, seal, _ = next(x for x in walk.blocks(self.rows+[a, b])
                                         if x[0].event == self.f.event)
            return seal, mod.predict(f, r, cutoff)

        self.assertEqual(predict(row, future), predict(replace(row, x=100, home_count=104),
                                                       replace(future, y=99, away_count=91)))

    def test_reject_cross_league_duplicate_replay_target(self):
        row = self.rows[0]
        for f in (replace(row.fixture, league="FBS"), replace(row.fixture, event="target"),
                  replace(row.fixture, event="1"), replace(row.fixture, event=mod.CUP)):
            r = replace(row, fixture=f, provider=mod.SOURCE[f.league][1])
            with self.assertRaisesRegex(ValueError, "history ID"):
                mod.predict(self.f, [r]+self.rows[1:], NOW)

    def test_bad_inputs(self):
        for change in (dict(home_count=0), dict(away_count=True), dict(x=-3),
                       dict(kind="shots_on_goal"), dict(provider="espn_cfb_team_box")):
            with self.assertRaises(ValueError):
                replace(self.rows[0], **change)
        for change in (dict(start=NOW.replace(tzinfo=None)), dict(home="0"), dict(week=0)):
            with self.assertRaises(ValueError):
                replace(self.f, **change)
        with self.assertRaises(TypeError):
            replace(self.f, total_line=43.5)

    def test_thin_history_and_no_variation(self):
        for f, r in ((self.f, self.rows[:23]), (replace(self.f, home="X"), self.rows),
                     (self.f, [replace(v, home_count=62, away_count=62) for v in self.rows])):
            with self.assertRaises(ValueError):
                mod.predict(f, r, NOW)

    def test_bad_source_join(self):
        with TemporaryDirectory() as tmp:
            g, a = Path(tmp)/"games", Path(tmp)/"activity"
            raw = ",".join(walk.GAMES)+"\nNFL,1,2,3,10,24,0,2026-11-05T15:00:00+00:00,2026-11-05,4\n"
            g.write_text(raw)
            a.write_text(",".join(walk.PACE)+"\nNFL,1,3,2,67,71,offensive_plays,espn_nfl_team_box\n")
            with self.assertRaisesRegex(ValueError, "activity identity"):
                walk.load(g, a)
            g.write_text(raw.replace("week", "week,ml"))
            with self.assertRaisesRegex(ValueError, "unexpected fields"):
                walk.load(g, a)
            g.write_text(raw+raw.splitlines()[-1]+"\n")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                walk.load(g, a)


class Grade(unittest.TestCase):
    def setUp(self):
        self.d = np.array([-7, 1, 3]), np.array([41, 45, 59]), np.array([[.3, .4, .3]])

    def test_line_orientation(self):
        q = dict(status="OK", orientation="OK", home_ml=410, away_ml=-550,
                 home_spread=9.5, away_spread=-9.5)
        self.assertTrue(grade.valid_board(q))
        for edit in (dict(home_spread=-9.5, away_spread=9.5), dict(home_spread=8.5),
                     dict(status="hold"), dict(home_ml=-550), dict(away_ml="nan")):
            self.assertFalse(grade.valid_board(dict(q, **edit)))

    def test_push_and_home_sign(self):
        for market, line, actual, target, push in (("ATS", 7, None, 1., .3),
                                                   ("ML", None, 0, .7, 0.),
                                                   ("OU", 45, 0, .5, .4)):
            y, p, refund = grade.contract(self.d, (17, 24), market, line)
            self.assertEqual(y, actual)
            self.assertAlmostEqual(p[0], target)
            self.assertAlmostEqual(refund[0], push)

    def test_invalid_line(self):
        for m, line in (("OU", -7), ("ML", 0.), ("ATS", .25), ("ATS", None)):
            with self.assertRaises(ValueError):
                grade.contract(self.d, (17, 24), m, line)

    def test_crps_against_threshold_sum(self):
        for v in self.d[:2]:
            for y in (-9, 1, 51, 62):
                p = self.d[2]
                brute = sum((p[0, v <= z].sum()-int(y <= z))**2 for z in range(-10, 64))
                self.assertAlmostEqual(grade.ladder(v, p, y)[0], brute)

    def test_losses_and_paired_intervals(self):
        p = np.array([[0., .5], [1., .5], [.4, .5]])
        b, ll, a = grade.losses(np.array([[1], [0], [1]]), p)
        self.assertEqual(b[0, 0], 1.)
        self.assertAlmostEqual(ll[0, 0], -np.log(1e-6))
        self.assertEqual(a[0, 1], .5)
        ci, hi = grade.intervals(b, ll, [1, 1, 2])
        np.testing.assert_allclose(ci[:, 0], 0)
        self.assertEqual(hi[0], 0)
