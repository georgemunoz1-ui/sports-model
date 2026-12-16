import json
import math
from pathlib import Path
import unittest
from research import v3_acceptance as gates
from research.v3_acceptance import (location_gate,e03_route,e04_gate,practical_gate,phase_gate,minor_upper_95,grounding_gate,market_refit_required,distribution_promotion_coverage_gate)

class V3ClosureTests(unittest.TestCase):
    def test_location(self):
        self.assertEqual(location_gate(199,0,-1,-1,True),"BLOCKED")
        self.assertEqual(location_gate(200,1.5,-.01,-.01,True),"PASS")
        self.assertEqual(location_gate(200,1.5001,-1,-1,True),"STATUS_LOCATION_REBUILD_REQUIRED")
        self.assertEqual(location_gate(200,0,-1,0,True),"STATUS_LOCATION_REBUILD_REQUIRED")
        self.assertEqual(location_gate(200,0,-1,-1),"BLOCKED")
    def test_scale_routes(self):
        def route(c, n=250, crps=True, z=True, loc=True, fresh=True, verified=True):
            return e03_route(c,crps,z,loc,fresh,n=n,evidence_verified=verified)
        for c in (.75,.755,.76,.8,.84,.845,.85):
            self.assertEqual(route(c),"PASS_E03_RESEARCH")
        for c in (.749999,.850001):
            self.assertEqual(route(c),"E04_FROZEN_SCALE_RESEARCH")
        self.assertTrue(route(.8,crps=False).startswith("ABORT_E03_RETAIN"))
        self.assertTrue(route(.8,z=False).startswith("ABORT_E03_RETAIN"))
        self.assertEqual(route(.8,loc=False),"BLOCKED")
        self.assertEqual(route(.8,verified=False),"BLOCKED")
        self.assertEqual(route(.8,fresh=False),"BLOCKED")
        self.assertEqual(route(.8,crps=None),"BLOCKED")
    def test_tail(self):
        def gate(c=.8, crps0=8., crps1=8.016, is0=48., is1=48.,
                 b=.001999,n=250,frozen=True,verified=True):
            return e04_gate(c,crps0,crps1,is0,is1,b,n=n,scale_frozen=frozen,evidence_verified=verified)
        self.assertEqual(gate(.75),"PASS_E04_RESEARCH")
        self.assertEqual(gate(.85),"PASS_E04_RESEARCH")
        self.assertTrue(gate(.749999).startswith("ABORT"))
        self.assertTrue(gate(.850001).startswith("ABORT"))
        self.assertTrue(gate(b=.002).startswith("ABORT"))
        self.assertTrue(gate(crps1=math.nextafter(8.*1.002,math.inf)).startswith("ABORT"))
        self.assertTrue(gate(is1=math.nextafter(48.,math.inf)).startswith("ABORT"))
        self.assertEqual(gate(frozen=False),"BLOCKED")
        self.assertEqual(gate(verified=False),"BLOCKED")
        self.assertEqual(gate(crps0=-1),"BLOCKED")
        self.assertEqual(gate(crps1=float("nan")),"BLOCKED")
        self.assertEqual(gate(is0=float("inf")),"BLOCKED")
        self.assertEqual(gate(crps0=0,crps1=0,is0=0,is1=0),"PASS_E04_RESEARCH")
        self.assertTrue(gate(crps0=0,crps1=.0001).startswith("ABORT"))
        for factor in (.01,1.,100.):
            self.assertEqual(gate(crps0=8*factor,crps1=(8*factor)*1.002,is0=48*factor,is1=48*factor),"PASS_E04_RESEARCH")
    def test_shared_coverage_band(self):
        for i in range(700,901):
            c=i/1000
            route=e03_route(c,True,True,True,True,n=250,evidence_verified=True)
            tail=e04_gate(c,8,8,48,48,0,n=250,scale_frozen=True,evidence_verified=True)
            self.assertEqual(route=="PASS_E03_RESEARCH",tail=="PASS_E04_RESEARCH",c)
            self.assertEqual(route=="PASS_E03_RESEARCH",.75<=c<=.85,c)
    def test_sample_floors(self):
        for n in (0,199,249):
            self.assertEqual(e03_route(.8,True,True,True,True,n=n,evidence_verified=True),"INSUFFICIENT_SAMPLE")
            self.assertEqual(e04_gate(.8,8,8,48,48,0,n=n,scale_frozen=True,evidence_verified=True),"INSUFFICIENT_SAMPLE")
        for n in (250,399,400):
            self.assertEqual(e03_route(.8,True,True,True,True,n=n,evidence_verified=True),"PASS_E03_RESEARCH")
            self.assertEqual(e04_gate(.8,8,8,48,48,0,n=n,scale_frozen=True,evidence_verified=True),"PASS_E04_RESEARCH")
        for n in (249,250,399):
            self.assertEqual(distribution_promotion_coverage_gate(.8,n=n,evidence_verified=True),"INSUFFICIENT_SAMPLE")
        for c in (.75,.8,.85):
            self.assertEqual(distribution_promotion_coverage_gate(c,n=400,evidence_verified=True),"PASS_PROMOTION_COVERAGE_ONLY")
        self.assertEqual(distribution_promotion_coverage_gate(.7499,n=400,evidence_verified=True),"HOLD")
        self.assertEqual(distribution_promotion_coverage_gate(.8,n=400),"BLOCKED")
        for n in (True,-1,250.5,None):
            self.assertEqual(e03_route(.8,True,True,True,True,n=n,evidence_verified=True),"BLOCKED")
    def test_plan_code_sync(self):
        plan=json.loads((Path(__file__).resolve().parents[2]/"docs/research/V3_EXECUTION_PLAN_20261211.json").read_text())
        d=plan["residual_closures"]["D"]
        self.assertEqual(tuple(d["E03"]["coverage_target"]),gates.COVERAGE_BAND)
        self.assertEqual(tuple(d["E03"]["tail_trigger_coverage_strictly_outside"]),gates.COVERAGE_BAND)
        self.assertEqual(tuple(d["E04"]["central_80_coverage_inclusive"]),gates.COVERAGE_BAND)
        self.assertNotIn("intermediate_disposition",d["E03"])
        self.assertNotIn("delta_crps_max",d["E04"])
        self.assertNotIn("delta_interval_score_max",d["E04"])
        self.assertEqual(d["E04"]["crps_max_ratio"],gates.CRPS_MAX_RATIO)
        self.assertEqual(d["E04"]["interval_score_max_ratio"],gates.IS80_MAX_RATIO)
        self.assertEqual(d["E04"]["delta_spread_total_class_sum_brier_strictly_below"],gates.E04_BRIER_MAX_DELTA_EXCLUSIVE)
        for key in ("E03","E04"):
            self.assertEqual(d[key]["min_unique_oot_games_diagnostic"],gates.DIAGNOSTIC_MIN_N)
        self.assertEqual(d["promotion_coverage"]["min_unique_oot_games"],gates.PROMOTION_MIN_N)
        self.assertEqual(tuple(d["promotion_coverage"]["coverage_inclusive"]),gates.COVERAGE_BAND)
        self.assertEqual(plan["validation"]["coverage_sample_is_promotion_threshold"],False)
        self.assertEqual(plan["disposition"]["action_authority"],False)
        self.assertEqual(plan["disposition"]["official_units"],0)
    def test_practical(self):
        self.assertEqual(practical_gate("spread_class_sum",-.003,-.0001,-.001,True,True,True),"PASS_STATISTICAL_RESEARCH_GATE")
        self.assertEqual(practical_gate("winner_binary",-.002,0,-.001,True,True,True),"HOLD")
        self.assertEqual(practical_gate("spread_class_sum",-.00299,-.001,-.001,True,True,True),"HOLD")
        self.assertEqual(practical_gate("total_class_sum",-.003,-.001,-.001,True,True,False),"BLOCKED")
        self.assertEqual(practical_gate("winner_binary",-.002,-.001,0,True,True,True),"HOLD")
    def test_phases(self):
        self.assertEqual(phase_gate({"early":30,"late":70},100,True),"PASS_PHASE_GATE")
        self.assertEqual(phase_gate({"early":29,"late":71},100,True),"CONDITIONAL_SHADOW_ONLY")
        self.assertEqual(phase_gate({"early":30,"late":70},90,True),"BLOCKED")
    def test_grounding(self):
        z={k:0 for k in ("WRONG_PLAYER","WRONG_TEAM","FALSE_CLEAR_MANDATORY_STRATUM_C","TEMPORAL_LEAKAGE")}
        self.assertAlmostEqual(minor_upper_95(300,0),.009936081944457708)
        self.assertAlmostEqual(minor_upper_95(300,1),.01571455489158395)
        self.assertEqual(grounding_gate(300,z,0,True),"PASS_GROUNDING_ONLY")
        self.assertEqual(grounding_gate(300,z,1,True),"HOLD_MORE_GROUNDING_EVIDENCE")
        self.assertEqual(grounding_gate(472,z,1,True),"HOLD_MORE_GROUNDING_EVIDENCE")
        self.assertEqual(grounding_gate(473,z,1,True),"PASS_GROUNDING_ONLY")
        self.assertEqual(grounding_gate(300,{**z,"WRONG_PLAYER":1},0,True),"HOLD_EXTRACTION_SAFETY")
        self.assertEqual(grounding_gate(300,z,0),"BLOCKED_DEPENDENCE_NOT_VERIFIED")
        self.assertEqual(grounding_gate(300,z,0,True,.02),"HOLD_MORE_GROUNDING_EVIDENCE")
    def test_market(self):
        x={"native_parent_sha256":"a"*64,"conditional_scale_sha256":"b"*64,"tail_law_sha256":"c"*64,"settlement":"FULL_GAME_OT","information_set":"native"}
        self.assertEqual(market_refit_required(x,x,False,True,True,True),"BLOCKED_SCALE_TAIL")
        self.assertEqual(market_refit_required(x,{**x,"conditional_scale_sha256":"d"*64},True,True,True,True),"REFIT_AND_REVALIDATE_MKT02A_B")
        self.assertEqual(market_refit_required(x,x,True,True,False,True),"BLOCKED_CALIBRATION_OR_QUOTE")
        self.assertEqual(market_refit_required(x,x,True,True,True,True),"IDENTITY_GATE_PASS_ONLY")
if __name__=="__main__": unittest.main()
