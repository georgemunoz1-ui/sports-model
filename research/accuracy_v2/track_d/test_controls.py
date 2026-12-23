"""Synthetic Track D control tests. No event or qualification credit."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest

from .controls import (
    CellPosterior, Contract, TrainingObservation, allocate_observations,
    compute_voi, gate_diagnostic, grid_search_tau, optimal_select_decision,
)


BAD = (None, float("nan"), float("inf"), float("-inf"), "0.1", True)


class ControlsTest(unittest.TestCase):
    def test_fail_closed(self):
        for bad in (*BAD, 0, -1, 1.5):
            self.assertEqual(optimal_select_decision(.9, .4, bad, .5), "SKIP_INVALID_THRESHOLD")
        for bad in BAD:
            for args in [(bad, .4, .2, .1), (.5, bad, .2, .1), (.5, .4, .2, bad)]:
                self.assertTrue(optimal_select_decision(*args).startswith("SKIP_"))

    def test_quarantine_inclusive_and_never_relaxed(self):
        for tau in [.01, .12, .3, 1]:
            for p, q in [(.7, .58), (.58, .7), (.9, .3)]:
                self.assertEqual(optimal_select_decision(p, q, tau, .1), "SKIP_QUARANTINE")
            self.assertEqual(optimal_select_decision(.69, .58, tau, .1), "SHADOW_ONLY")

    def test_gate_requires_every_condition(self):
        metrics = [200, 100, True, .001, -.001]
        for index, bad in enumerate([199, 99, False, 0, 0]):
            trial = metrics.copy()
            trial[index] = bad
            result = gate_diagnostic(*trial)
            self.assertEqual(len(result.failures), 1)
            self.assertFalse(result.all_conditions_met)
            self.assertFalse(result.qualifies)
        for index in range(5):
            for bad in BAD:
                if bad is True and index == 2:
                    continue
                trial = metrics.copy()
                trial[index] = bad
                with self.assertRaises(ValueError):
                    gate_diagnostic(*trial)
        self.assertTrue(gate_diagnostic(*metrics).all_conditions_met)
        with self.assertRaises(ValueError):
            gate_diagnostic(200, 201, True, .1, -.04)

    def test_voi_priority_only(self):
        a = CellPosterior("a", 30, .8, .01)
        b = CellPosterior("b", 80, -.05, .002)
        c = CellPosterior("c", 10, .01, .008)
        result = compute_voi(a, obs_variance=.01)
        self.assertAlmostEqual(result.voi, .005)
        self.assertEqual(allocate_observations([a], 0, obs_variance=.01), ())
        ranked = allocate_observations([b, c, a], 2, obs_variance=.01)
        self.assertEqual([r.cell_id for r in ranked], ["a", "c"])
        with self.assertRaises(ValueError):
            allocate_observations([a, a], 2, obs_variance=.01)
        for bad in (*BAD, 0, -1):
            with self.assertRaises(ValueError):
                compute_voi(replace(a, skill_var=bad), obs_variance=.01)
            with self.assertRaises(ValueError):
                compute_voi(replace(a, n_picks=bad), obs_variance=.01)
            with self.assertRaises(ValueError):
                compute_voi(a, obs_variance=bad)

    def test_authority_cannot_be_overridden(self):
        for result in (compute_voi(CellPosterior("c", 1, .1, .04), obs_variance=.01),
                       gate_diagnostic(200, 100, True, .05, -.02),
                       self.fit(self.training())):
            self.assertFalse(result.qualifies or result.action_authority or result.official_units)
            for name in ("qualifies", "action_authority", "official_units"):
                with self.assertRaises(TypeError):
                    replace(result, **{name: True})
                with self.assertRaises((AttributeError, TypeError)):
                    setattr(result, name, True)

    origin = datetime(2000, 1, 1, tzinfo=timezone.utc)

    def training(self):
        rows = []
        for j in range(30):
            contract = Contract(str(j), "NFL", "TOTAL", "OVER", 41.5, "FT")
            times = [self.origin + timedelta(hours=j*6+i) for i in (0, 1, 2, 5)]
            rows.append(TrainingObservation(contract, contract, "test", .55, .5, 1, *times))
        return rows

    def fit(self, rows, candidates=(.05, .1, .12)):
        return grid_search_tau(rows, candidates=candidates, registered_at=self.origin,
                               cutoff=self.origin + timedelta(days=10))

    def test_training_only_grid(self):
        rows = self.training()
        with self.assertRaises(ValueError):
            grid_search_tau(rows, candidates=(.1,), registered_at=rows[0].settled_at,
                            cutoff=self.origin + timedelta(days=10))
        result = self.fit(rows)
        self.assertEqual(result, self.fit(rows[::-1]))
        self.assertEqual(result.tau_star, .1)
        self.assertAlmostEqual(result.train_brier_gain, .25 - .45**2)
        for sample in [rows[:-1], [replace(r, outcome=0) for r in rows]]:
            rejected = self.fit(sample)
            self.assertIsNone(rejected.tau_star)
            self.assertTrue(rejected.rejected_because)
        for grid in [(), (.13,), (.1, float("nan"))]:
            with self.assertRaises(ValueError):
                self.fit(rows, grid)

    def test_invalid_rows_and_leakage_rejected(self):
        rows = self.training()
        x = rows[-1]
        for field in (dict(side="UNDER"), dict(line=42.5), dict(event_id="other"),
                      dict(product="ATS", side="HOME"), dict(settlement_id="1H")):
            rows[-1] = replace(x, market=replace(x.market, **field))
            with self.assertRaises(ValueError):
                self.fit(rows)
        for bad in (rows[0], {}, replace(x, issued_at=x.captured_at),
                    replace(x, issued_at=x.starts_at), replace(x, model_id="other"),
                    replace(x, settled_at=self.origin+timedelta(days=10)),
                    replace(x, starts_at=x.starts_at.replace(tzinfo=None)),
                    replace(x, outcome=None), replace(x, market_prob=float("nan"))):
            rows[-1] = bad
            with self.assertRaises(ValueError):
                self.fit(rows)
