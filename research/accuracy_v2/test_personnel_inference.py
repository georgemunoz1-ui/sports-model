"""Synthetic events only, including the hosted integration with the pinned fit."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from models.nfl.contextual.base_features import MODEL_FEATURES
from models.nfl.contextual.model import FAMILIES, load_artifact
from .personnel_inference import infer, PARENT, digest

NOW = "2026-12-20T17:05:00Z"
START = "2026-12-20T18:00:00Z"
KEY = "2026_15_JAX_HOU"
QB1, QB2, QB3, WR = [f"00-{i:07}" for i in range(1, 5)]


def params(extra):
    keys = MODEL_FEATURES + extra
    n = len(keys)
    heads = {}
    for key, center in (("home_margin", 0.), ("total_points", 44.), ("home_win", 0.)):
        coefficients = dict(qb_quality_diff=2., WRTE_out_snap_diff=-1.)
        heads[key] = dict(coefficient=[coefficients.get(k, 0.) for k in keys], intercept=center,
                          center=[0.]*n, scale=[1.]*n, impute=[0.]*n)
    return dict(feature_names=keys, heads=heads, model_id=PARENT, training_seasons=[2025], market_input=False)


def team(qb, name, inactive):
    return dict(qb_id=qb, qb_name=name, active_ids=[qb], active_names={qb:name}, inactive_ids=list(inactive),
                inactive_names=inactive, source_sha256="b"*64, qb_confirmed=True)


class ConfirmedPersonnel(unittest.TestCase):
    def setUp(self):
        self.event = dict(event_id=KEY, home_team="HOU", away_team="JAX", start_time_utc=START,
                          gameday="2026-12-20", gametime="13:00")
        self.base = dict.fromkeys(MODEL_FEATURES, 0.)
        self.base.update(game_id=KEY, home_team="HOU", away_team="JAX", season=2026, week=15, pace_seconds_sum=60.)
        self.roster = dict(event_id=KEY, start_time_utc=START, status="VERIFIED", retrieved_at_utc=NOW, teams={
            "JAX":team(QB2, "Replacement", {QB1:"Original"}),
            "HOU":team(QB3, "Starter", {WR:"Receiver"})})
        state = dict(report_status="OFFICIAL_GAME_STATUS", official_game_status_capture=dict(
                     receipt_sha256="a"*64, captured_utc=NOW), quarterbacks={"JAX":dict(id=QB1), "HOU":dict(id=QB3)},
                     injury_observations=[dict(team="JAX", player="Original", position="QB", practice=None,
                                               game_status="OUT"),
                                          dict(team="HOU", player="Receiver", position="WR", practice=None,
                                               game_status="QUESTIONABLE")])
        self.context = dict(weekly_state=dict(state_id="d"*64),
                            personnel=dict(state=state, source="schedule", source_sha256="e"*64,
                                           event_id=KEY, retrieved_at_utc=NOW, available_by_utc=NOW))
        self.fit = dict(arms={"combined":params(FAMILIES["combined"])}, airports={},
                        state=dict(qb_ratings={}, last_qb={}, roles={"HOU|receiver":[
                            dict(date="2025-12-26", id="sample", share=.75)]}),
                        final_score_residuals=[[i,j] for i in range(-9,10) for j in range(-9,10)],
                        simulation_v2=dict(tie_rate=.01))
        self.recovered = params([])

    def run_case(self, **pins):
        weekly = dict(qb_state=dict(qb_ratings={QB1:dict(sum=50,n=200), QB2:dict(sum=-50,n=200),
                                                QB3:dict(sum=0,n=200)}, last_qb={"HOU":QB3,"JAX":QB1}))
        with patch("models.nfl.contextual.weekly_state.for_event", return_value=weekly), \
             patch("models.nfl.contextual.weekly_state.require_features", return_value={}):
            return infer(self.fit, self.recovered, self.base, self.context, self.event, NOW, self.roster,
                         artifact_sha256=pins.get("fit", digest(self.fit)),
                         roster_sha256=pins.get("roster", digest(self.roster)))

    def test_replacement_and_weighted_rotation(self):
        before = digest(self.context)
        out = self.run_case()
        self.assertEqual(before, digest(self.context))
        self.assertTrue(out["starter_changes"]["JAX"]["replacement"])
        self.assertEqual(out["features"]["WRTE_out_snap_diff"], .75)
        self.assertEqual(out["features"]["qb_quality_diff"], .1)
        self.assertAlmostEqual(out["prediction"]["home_margin"], -.55)
        self.assertNotEqual(out["joint_delta"]["sigma_margin"], 0)
        self.assertFalse(out["action_authority"])
        self.assertFalse(out["publication_eligible"])
        self.assertEqual(out["identity"], self.run_case()["identity"])

    def test_scratch_without_injury_is_not_injury(self):
        self.roster["teams"]["HOU"]["inactive_names"][WR] = "Healthy"
        out = self.run_case()
        self.assertEqual(out["features"]["WRTE_out_snap_diff"], 0)
        self.assertEqual(out["features"]["WRTE_questionable_sum"], 1)

    def test_reject_incomplete_conflicting_or_stale(self):
        for key in ("fit", "roster"):
            with self.assertRaises(ValueError):
                self.run_case(**{key:"0"*64})
        root = self.roster
        team_row = root["teams"]["HOU"]
        for obj,key,value in ((root,"retrieved_at_utc",START), (root,"event_id","another"),
                              (root,"status","HOLD"), (team_row,"qb_confirmed",False),
                              (team_row,"qb_id",WR), (team_row,"active_ids",[QB3,QB3]),
                              (team_row,"inactive_names",{WR:"Starter"})):
            with self.subTest(key=key), patch.dict(obj,{key:value}), self.assertRaises(ValueError):
                self.run_case()
        with patch.dict(root["teams"], JAX=team(QB1,"Original",{})), self.assertRaisesRegex(ValueError,"ACTIVE_OUT"):
            self.run_case()

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS")=="true", "Hosted fitted model integration")
    def test_pinned_fit_synthetic_event(self):
        from scripts.daily_nfl_recovery import MODEL_SHA256
        folder = Path(__file__).resolve().parents[2]/"data/nfl/contextual_v1"
        self.fit = load_artifact(folder/"model_packed.json")
        self.recovered = json.loads((folder/"recovered_parameters.json").read_text())
        out = self.run_case(fit=MODEL_SHA256)
        self.assertEqual(out["features"]["WRTE_out_diff"], 1)
        self.assertEqual(out["features"]["qb_change_diff"], -1)
        self.assertNotEqual(out["joint_delta"]["p_home_win_conditional_non_tie"], 0)
        self.assertNotEqual(out["joint_delta"]["sigma_margin"], 0)
        from math import exp
        audit = {}
        for label, arm in (("before", out["baseline"]), ("after", out)):
            law = arm["joint"]
            z = arm["contribution_trace"]["home_win"]["linear_value"]
            p = 1/(1+exp(-z))
            self.assertAlmostEqual(p, law["p_home_win_conditional_non_tie"], 12)
            self.assertAlmostEqual(p*(1-law["p_tie"]), law["p_home_win"], 12)
            audit[label] = dict(logit=z, fitted=arm["prediction"], law=law)
        self.assertNotEqual(audit["before"]["law"]["measure_sha256"], audit["after"]["law"]["measure_sha256"])
        print("PERSONNEL_RECONCILIATION_SYNTHETIC", json.dumps(audit,allow_nan=False),flush=True)
        print("NFL_PERSONNEL_SYNTHETIC_ONLY", MODEL_SHA256, out["identity"], out["joint_delta"], flush=True)
