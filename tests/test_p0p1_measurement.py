import copy,unittest
from research.p0p1_measurement import *
from scripts.research_coverage_readback import paired_stats,cdf_gap,receipt,manifest,build
import numpy as np
import json,tempfile,hashlib
from pathlib import Path

class Contracts(unittest.TestCase):
    def test_recovery(self):
        k=dict(day="2026-12-14",asof="2026-12-14T16:01:00Z",deadline="2026-12-14T16:00:00Z",next_start="2026-12-14T20:00:00Z",
               missing_verified=True,active_run=False,consumed_keys=[],owner_authorized=True)
        self.assertEqual(recovery_intent(**k)["state"],"ELIGIBLE_INTENT_ONLY")
        for field,val in [("active_run",True),("missing_verified",False),("owner_authorized",False),("consumed_keys",["daily-delivery/2026-12-14"]),("asof","2026-12-14T21:00:00Z")]:
            self.assertEqual(recovery_intent(**dict(k,**{field:val}))["state"],"HOLD")
        self.assertFalse(recovery_intent(**k)["dispatch_performed"])
    def test_archival(self):
        j=dict(job_id="RJ-005",units_done=11,units_total=17,status="RUNNING",deadline_utc="2026-09-16T17:00:00Z")
        r=archival_candidate(j,{})
        self.assertEqual((r["missing_units"],r["candidate_status"],r["health_override"]),(6,"BLOCKED_EXTERNAL_EVIDENCE",False))
        p={k+"_sha256":"a"*64 for k in ("owner_decision","backup_search_manifest","dependency_audit","negative_tests_receipt")}
        self.assertFalse(archival_candidate(j,p)["terminal_closure"])
    def row(self):
        e=dict(event_id="CBB:1",home_id="1",away_id="2");cut="2026-12-14T17:00:00Z"
        q=dict(e,home_line=-3.5,away_line=3.5,settlement="FULL_GAME_INCLUDING_OVERTIME",quote_time_verified=True,observed="2026-12-14T16:00:00Z",retrieved="2026-12-14T16:01:00Z",receipt_sha256="a"*64)
        n=dict(e,home_margin=5,quote_sha256="a"*64,receipt_sha256="b"*64,fit_sha256="d"*64,model_id="native",cutoff="2026-12-14T16:15:00Z",writer="2026-12-14T16:30:00Z")
        p=dict(n,home_margin=1,receipt_sha256="c"*64,fit_sha256="e"*64,model_id="pace")
        return dict(e,league="CBB",date="2026-12-14",start="2026-12-14T19:00:00Z",cutoff=cut,quote=q,native=n,pace=p,neutral=False)
    def test_pair(self):
        r=self.row();v=set(k*64 for k in "abc")
        out=paired_contract(r,v);self.assertEqual((out["native_side"],out["pace_side"],out["underdog_side"]),(1,-1,-1))
        self.assertEqual(paired_metrics([dict(out,actual_home_margin=5)])["disagree"]["native"],1)
        self.assertEqual(paired_metrics([dict(out,actual_home_margin=3.5)]),{})
        for key,field,val in [("quote","quote_time_verified",False),("quote","away_line",-3.5),("quote","event_id","CBB:99"),("native","writer","2026-12-14T20:00:00Z"),("pace","quote_sha256","f"*64)]:
            bad=copy.deepcopy(r);bad[key][field]=val
            with self.assertRaises(ValueError):paired_contract(bad,v)
        with self.assertRaises(ValueError):paired_contract(r,set())

    def test_unresolved_spreads_do_not_count_in_any_group(self):
        pair = paired_contract(self.row(), {k * 64 for k in "abc"})
        decided = [
            dict(pair, actual_home_margin=5),
            dict(pair, event_id="CBB:2", neutral=True, native_side=-1, actual_home_margin=2),
        ]
        expected = paired_metrics(decided)
        self.assertEqual(expected["all"], dict(n=2, native=2, pace=1, home=1, underdog=1))
        for field in ("actual_home_margin", "home_line"):
            for value in (float("nan"), float("inf"), -float("inf"), None, True, "3"):
                with self.subTest(field=field, value=value):
                    unresolved = [
                        dict(row, event_id=row["event_id"] + "x", **{field: value})
                        for row in decided
                    ]
                    self.assertEqual(paired_metrics(unresolved), {})
                    self.assertEqual(paired_metrics(decided + unresolved), expected)
            missing = decided[0].copy()
            del missing[field]
            self.assertEqual(paired_metrics([missing]), {})
        overflow = dict(pair, actual_home_margin=-1e308, home_line=-1e308)
        self.assertEqual(paired_metrics([overflow]), {})

    def test_accounting(self):
        self.assertEqual(scoring_opportunity_accounting(88,5,23,94)["opportunities"],106)
        self.assertAlmostEqual(scoring_opportunity_accounting(88,11,10,84)["points_per_opportunity"],84/87)
        with self.assertRaises(ValueError):scoring_opportunity_accounting(5,6,0,0)
    def test_feature(self):
        f=dict(method="JOINT_FITTED_FEATURES",denominator="COMMON_POSSESSION_AND_OPPORTUNITY_ACCOUNTING",inputs=[dict(source_sha256="a"*64,available_at="2026-12-14T15:00:00Z",retrieved_at="2026-12-14T16:00:00Z")])
        self.assertEqual(incremental_feature_contract(f,"2026-12-14T17:00:00Z"),"SPECIFICATION_ONLY_NO_FIT")
        with self.assertRaises(ValueError):incremental_feature_contract(dict(f,method="ORTG_TIMES_FOUR_FACTORS"),"2026-12-14T17:00:00Z")
    def test_rotation(self):
        self.assertEqual(rotation_branch("nba",1,{str(i):53 for i in range(5)},[])["team_minutes"],265)
        with self.assertRaises(ValueError):rotation_branch("nba",1,{str(i):48 for i in range(5)},[])
        with self.assertRaises(ValueError):rotation_branch("cbb",0,{str(i):40 for i in range(5)},["1"])
    def test_scores(self):
        v=paired_stats(np.array([80,81]),np.array([75,76]),"cbb")
        self.assertEqual(v["context_status"],"LOW_SUPPORT_HOLD")
        self.assertFalse(v["new_quote_ladder_allowed"])
        with self.assertRaises(ValueError):paired_stats(np.array([1.0]),np.array([0.0]),"nba")
        with self.assertRaises(ValueError):paired_stats(np.array([1]),np.array([1]),"cbb")
        self.assertEqual(paired_stats(np.array([1]),np.array([1]),"mls")["tie_sample"],1)
        self.assertEqual(cdf_gap(np.array([1,2]),{"support":[1,2],"masses":[.5,.5]}),0)
        with self.assertRaises(ValueError):cdf_gap(np.array([3]),{"support":[1,2],"masses":[.5,.5]})
    def test_missing(self):
        with tempfile.TemporaryDirectory() as d:
            r=build(Path(d),"2026-12-14","1","1","a"*40,"2026-12-14T18:00:00Z")
            self.assertEqual(len(r["stages"]),10)
            self.assertIsNone(r["stages"]["nba"]["winner_rows_readback"])
            self.assertFalse(r["full_slate_certified"])
    def test_manifest_tamper_and_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            rec=dict(schema="sports.daily_card_stage.v1",stage="nba",date="2026-12-14",run_id="1",run_attempt="1",code_sha="a"*40,
                     producer=dict(run_id="1",run_attempt="1",commit="a"*40,execution="github_actions"),action_authority=False,official_units=0,qualification="NO_PICK",
                     started_at_utc="2026-12-14T15:00:00Z",finished_at_utc="2026-12-14T15:01:00Z")
            (p/"stage_receipt.json").write_text(json.dumps(rec));(p/"stage_manifest.json").write_text(json.dumps({"stage_receipt.json":hashlib.sha256((p/"stage_receipt.json").read_bytes()).hexdigest()}))
            self.assertEqual(receipt(p,"nba","2026-12-14","1","1","a"*40)[0],rec)
            with self.assertRaises(ValueError):receipt(p,"nba","2026-12-14","2","1","a"*40)
            (p/"unbound.txt").write_text("x")
            with self.assertRaises(ValueError):manifest(p)
if __name__=="__main__":unittest.main()
