import unittest
from research.v3_acceptance import (location_gate,e03_route,e04_gate,practical_gate,phase_gate,minor_upper_95,grounding_gate,market_refit_required)

class V3ClosureTests(unittest.TestCase):
    def test_location(self):
        self.assertEqual(location_gate(199,0,-1,-1,True),"BLOCKED")
        self.assertEqual(location_gate(200,1.5,-.01,-.01,True),"PASS")
        self.assertEqual(location_gate(200,1.5001,-1,-1,True),"STATUS_LOCATION_REBUILD_REQUIRED")
        self.assertEqual(location_gate(200,0,-1,0,True),"STATUS_LOCATION_REBUILD_REQUIRED")
        self.assertEqual(location_gate(200,0,-1,-1),"BLOCKED")
    def test_scale_routes(self):
        self.assertEqual(e03_route(.749,True,True,True,True,True),"E04_FROZEN_SCALE_RESEARCH")
        self.assertEqual(e03_route(.85,True,True,True,True,True),"HOLD_REVIEW_COVERAGE_BAND")
        self.assertEqual(e03_route(.76,True,True,True,True,True),"PASS_E03_RESEARCH")
        self.assertEqual(e03_route(.8,True,True,False,True,True),"BLOCKED")
    def test_tail(self):
        self.assertEqual(e04_gate(.84,.005,.005,.001999,True,True),"PASS_E04_RESEARCH")
        self.assertTrue(e04_gate(.84,.005,.005,.002,True,True).startswith("ABORT"))
        self.assertTrue(e04_gate(.75999,0,0,0,True,True).startswith("ABORT"))
        self.assertTrue(e04_gate(.80,.00501,0,0,True,True).startswith("ABORT"))
        self.assertEqual(e04_gate(.8,0,0,0,False,True),"BLOCKED")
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
