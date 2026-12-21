"""Synthetic regression tests for the market-blind shadow only."""
import unittest
from unittest.mock import patch

from . import nfl_report_guard as g


class ReportGuard(unittest.TestCase):
    def setUp(self):
        names = list(g.AVAIL_FEATURES) + ["rest"]
        self.x = dict.fromkeys(names, 0.)
        self.x.update(rest=2., report_missing_count=2., WRTE_out_sum=3., out_role_unknown_count=1.)
        coefs = dict(rest=1., report_missing_count=-6., out_role_unknown_count=-1., WRTE_out_sum=-2.)
        fit = dict(feature_names=names, model_id=g.gate.COMBINED, training_seasons=[2025], market_input=False,
                   heads={})
        for name, base in [("home_win", 0.), ("home_margin", 0.), ("total_points", 44.)]:
            factor = 1. if name == "total_points" else .04
            fit["heads"][name] = dict(intercept=base, coefficient=[factor*coefs.get(k, 0.) for k in names],
                                      center=[0.]*len(names), scale=[1.]*len(names), impute=[0.]*len(names))
        self.fit = fit
        self.art = dict(arms=dict(combined=fit), final_score_residuals=[[6,-4],[-6,4],[0,0]]*40,
                        simulation_v2=dict(tie_rate=0.))
        self.pin = g.digest(self.art)

    def row(self):
        event = dict(event_id="2026_15_JAX_HOU", away_team="JAX", home_team="HOU",
                     start_time_utc="2026-12-20T18:00:00Z")
        native = g.predict(self.fit, self.x)
        diag = dict(model_id=g.gate.COMBINED, selected_arm="combined", features=self.x, market_input=False,
                    model_artifact_sha256=self.pin, event=event, cutoff_utc="2026-12-20T17:00:00Z",
                    arms=dict(combined=native), prediction=native["prediction"])
        return dict(**event, diagnostics=diag, model_id=g.gate.COMBINED, input_snapshot_hash=g.digest(self.x),
                    model_input_snapshot=self.x, availability_execution={"status":"VERIFIED"})

    def guard(self, row):
        return g.shadow_total(row, self.art, None, fit_sha256=self.pin, issued_utc="2026-12-20T17:05:00Z")

    def test_missing_or_refused_preserves_only_non_report_effects(self):
        row = self.row()
        prior = self.guard(row)
        self.assertEqual(prior["provenance"]["guarded_total_center"], 46.)
        self.assertFalse(prior["action_authority"] or prior["prospective_grade_eligible"])
        self.assertEqual(g.digest(self.art), self.pin)
        self.x.update(report_missing_count=0., WRTE_out_sum=15.)
        with patch.object(g.gate, "verify_nfl_total", side_effect=ValueError("STALE")) as verify:
            refused = self.guard(self.row())
            verify.assert_called_once()
        self.assertEqual(prior["support"], refused["support"])
        self.assertEqual(prior["masses"], refused["masses"])
        self.assertIn("REFUSED", refused["provenance"]["observation_state"])

    def test_verified_keeps_injury_but_removes_unknown_role_coefficient(self):
        self.x.update(report_missing_count=0.)
        with patch.object(g.gate, "verify_nfl_total", return_value={"distribution_sha256":"a"*64}):
            guarded = self.guard(self.row())
        self.assertEqual(guarded["provenance"]["guarded_total_center"], 40.)
        self.assertEqual(guarded["provenance"]["native_total_center"], 39.)
        self.assertEqual(g.digest(self.art), self.pin)

    def test_bad_parent_never_gets_a_prior(self):
        for field, value in [("input_snapshot_hash","bad"), ("start_time_utc","2026-12-20T17:01:00Z")]:
            with self.assertRaises(ValueError):
                self.guard(dict(self.row(), **{field:value}))
        row = self.row()
        row["diagnostics"]["prediction"]["total_points"] = 99
        with self.assertRaisesRegex(ValueError,"REPLAY"):
            self.guard(row)

    def test_held_stage_and_integrity(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from scripts import daily_card_workflow as daily
        identity = dict(run_id="1", run_attempt="1", code_sha="f"*40, date="2026-12-20")
        with TemporaryDirectory() as d:
            path = Path(d)
            daily.write(path/"stage_receipt.json",dict(identity,stage="nfl",action_authority=False))
            daily.write(path/"stage_manifest.json",daily.manifest(path,"stage_manifest.json"))
            self.assertEqual(g.stage_report(path,identity)["status"],"HOLD_NO_INDEX")
            with self.assertRaises(ValueError):
                g.stage_report(path,dict(identity,run_attempt="2"))
            (path/"extra").write_text("altered")
            with self.assertRaises(ValueError):
                g.stage_report(path,identity)
