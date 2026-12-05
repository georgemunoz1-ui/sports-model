import unittest
from datetime import datetime, timedelta, timezone

import numpy as np

from models.common import discrete_research as D, discrete_calibration as C
from models.common.total_recalibration import evaluate, read_game, build_card_calibrator


def game(index, **overrides):
    start = datetime(2025, 1, 1, 18, tzinfo=timezone.utc) + timedelta(days=index)
    return read_game(dict(dict(league="cbb", cohort="LOCAL_PRIMARY", final_status="official", model_id="native-v1", settlement="FULL_GAME_OT",
                               event_id=str(index), forecast_cutoff=(start - timedelta(hours=1)).isoformat(),
                               start_time_utc=start.isoformat(), result_available_at=(start + timedelta(hours=3)).isoformat(),
                               observed=103 if index % 3 else 99, support=[99, 101, 103], masses=[.7, .1, .2],
                               market_input=False, forecast_sha256="0"*64, result_source_sha256="1"*64), **overrides))


class TotalRecalibrationTests(unittest.TestCase):
    def test_later_block_scores_and_probability_integrity(self):
        out = evaluate([game(i) for i in range(48)], [game(i) for i in range(50, 80)])
        self.assertLess(out["crps_delta"], 0.)
        self.assertLess(abs(out["challenger"]["mean_minus_actual"]), abs(out["baseline"]["mean_minus_actual"]))
        self.assertAlmostEqual(sum(out["challenger"]["pit_decile_fractions"]), 1.)
        self.assertIsNotNone(out["crps_delta_week_bootstrap_95"])
        self.assertFalse(out["action_authority"])

    def test_single_day_does_not_fit(self):
        rows = [game(0, event_id=str(i)) for i in range(36)]
        out = evaluate(rows, [game(40)])
        self.assertIsNone(out["challenger"])

    def test_discrete_pit_crps_and_off_support_outcome(self):
        out = evaluate([], [game(0, observed=101, support=[100, 102], masses=[.5, .5])])
        self.assertAlmostEqual(out["baseline"]["crps"], .5)
        self.assertEqual(out["baseline"]["pit_decile_fractions"][5], 1)
        out = evaluate([], [game(0, observed=101, support=[101], masses=[1.])])
        np.testing.assert_allclose(out["baseline"]["pit_decile_fractions"], [.1] * 10)

    def test_reject_scope_overlap_and_result_leakage(self):
        trained = [game(i) for i in range(40)]
        for later in ([game(50, league="nba")], [game(50, event_id="4")], [game(38, event_id="extra")]):
            with self.assertRaises(ValueError):
                evaluate(trained, later)

    def test_margin_uses_signed_support_and_adjusts_only_width(self):
        def margin(i):
            return game(i, product="margin", support=[-12, -2, 2, 12], masses=[.2, .3, .3, .2],
                        observed=-2 if i % 2 else 2)
        training = [margin(i) for i in range(48)]
        out = evaluate(training, [margin(i) for i in range(50, 80)])
        self.assertEqual(out["intercept"], 0.)
        self.assertLess(out["challenger"]["mean_width90"], out["baseline"]["mean_width90"])
        self.assertLess(out["crps_delta"], 0.)
        self.assertEqual(build_card_calibrator(out, training)["product"], "margin")
        with self.assertRaises(ValueError):
            evaluate(training, [game(50)])

    def test_exported_total_applies_via_existing_card_slot(self):
        training = [game(i, league="nba") for i in range(48)]
        out = evaluate(training, [game(60, league="nba")])
        model = build_card_calibrator(out, training)
        base = D.make_distribution([99, 101, 103], [.7, .1, .2], product="total", league="nba",
                                   settlement="FULL_GAME_OT", model_id="native-v1",
                                   provenance={"event_id": "next", "cutoff": "2025-05-01T13:00:00Z"})
        law = C.apply(base, model)
        self.assertEqual(law["provenance"]["calibration_artifact_sha256"], model["artifact_sha256"])
        self.assertEqual(law["product"], "total")
        self.assertGreater(np.dot(law["support"], law["masses"]), 100.)

    def test_final_status_cohort_clock_and_native_formats(self):
        for status in ("provisional", "outside_scope", "community_reported", "timing_sensitivity", None):
            with self.assertRaises(ValueError):
                game(1, final_status=status)
        public = game(55, final_status="FINAL_PUBLIC_DIAGNOSTIC")
        self.assertEqual(evaluate([], [public])["evaluation_final_status"], "FINAL_PUBLIC_DIAGNOSTIC")
        with self.assertRaises(ValueError):
            evaluate([], [game(54), public])
        for overrides in ({"timing": "POST_START"}, {"cohort": "TIMING_SENSITIVITY"},
                          {"result_available_at": "2025-01-02T18:00:00+00:00"}):
            with self.assertRaises(ValueError):
                game(1, **overrides)
        with self.assertRaises(ValueError):
            evaluate([game(1)], [game(50, cohort="HOSTED_NATIVE")])
        law = {"support": [99, 101, 103], "masses": [.7, .1, .2]}
        native = dict(**law, league="cbb", product="total", settlement="FULL_GAME_OT", model_id="native-v1",
                      distribution_sha256=D.digest(law))
        with self.assertRaises(ValueError):
            evaluate([game(1)], [game(50, distribution=native)])
        with self.assertRaises(ValueError):
            game(1, distribution={**native, "distribution_sha256": "0" * 64})
        with self.assertRaises(ValueError):
            game(1, product="margin", support=[-1, 0, 1], observed=0)

    def test_market_status_and_invalid_pmf(self):
        for bad in (dict(market_input=True), dict(masses=[.7, .1, -.1]), dict(support=[99, 99, 103])):
            with self.assertRaises(ValueError):
                game(0, **bad)


if __name__ == "__main__":
    unittest.main()
