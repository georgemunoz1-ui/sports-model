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
    def row(self, number=1):
        event = dict(event_id=f"CBB:{number}", home_id="1", away_id="2",
                     start="2026-12-14T19:00:00Z", settlement="FULL_GAME_INCLUDING_OVERTIME")
        quote = dict(event, home_line=-3.5, away_line=3.5, quote_time_verified=True,
                     observed="2026-12-14T16:00:00Z", retrieved="2026-12-14T16:01:00Z",
                     receipt_sha256="a"*64)
        native = dict(event, arm="native", home_margin=5, quote_sha256="a"*64,
                      receipt_sha256="b"*64, fit_sha256="d"*64, model_id="native",
                      cutoff="2026-12-14T16:15:00Z", writer="2026-12-14T16:30:00Z")
        pace = dict(native, arm="pace", home_margin=1, receipt_sha256="c"*64,
                    fit_sha256="e"*64, model_id="pace")
        return dict(event, league="CBB", date="2026-12-14", cutoff="2026-12-14T17:00:00Z",
                    quote=quote, native=native, pace=pace, neutral=False)

    @staticmethod
    def receipts(candidate):
        return {r["receipt_sha256"]: r.copy() for r in
                (candidate["quote"], candidate["native"], candidate["pace"])}

    def settled(self, number=1, margin=5, line=-3.5):
        candidate = self.row(number)
        candidate["quote"].update(home_line=line, away_line=-line)
        if number == 2:
            candidate["neutral"] = True
            candidate["native"]["home_margin"] = 1
        pair = paired_contract(candidate, self.receipts(candidate))
        pair["receipt_sha256"] = hashlib.sha256(f"pair-{number}".encode()).hexdigest()
        result = dict({k: pair[k] for k in ("event_id", "home_id", "away_id", "start", "settlement")},
                      status="FINAL", void=False, actual_home_margin=margin,
                      receipt_sha256=hashlib.sha256(f"final-{number}".encode()).hexdigest())
        return dict(pair, result=result)

    @staticmethod
    def frozen(rows):
        receipts = {}
        for row in rows:
            pair = copy.deepcopy(row)
            result = pair.pop("result")
            receipts[pair["receipt_sha256"]] = pair
            receipts[result["receipt_sha256"]] = result
        return receipts

    def test_pair(self):
        row = self.row()
        proof = self.receipts(row)
        pair = paired_contract(row, proof)
        self.assertEqual((pair["native_side"], pair["pace_side"], pair["underdog_side"]), (1, -1, -1))
        self.assertEqual(pair["official_units"], 0)
        self.assertEqual(pair["status"], "STRUCTURALLY_VERIFIED_CANDIDATE_NOT_ENROLLED")
        with self.assertRaises(ValueError):
            paired_contract(row, set(proof))
        row["native"]["home_margin"] = -8
        with self.assertRaisesRegex(ValueError, "UNVERIFIED_RECEIPT"):
            paired_contract(row, proof)

    def test_quote_and_parent_identity(self):
        for key, fields in [
            ("quote", dict(quote_time_verified=1)), ("quote", dict(away_line=-3.5)),
            ("quote", dict(home_line=-1, away_line=True)), ("quote", dict(home_line=True, away_line=-1)),
            ("quote", dict(home_line=-3.25, away_line=3.25)), ("quote", dict(home_line=0, away_line=0)),
            ("quote", dict(home_line=float("inf"), away_line=-float("inf"))),
            ("quote", dict(event_id="CBB:99")), ("quote", dict(settlement="REGULATION")),
            ("native", dict(home_id="2")), ("pace", dict(start="2026-12-14T19:05:00Z")),
            ("native", dict(home_margin=True)), ("pace", dict(quote_sha256="f"*64)),
            ("pace", dict(model_id="native")), ("pace", dict(model_id=" ")),
            ("native", dict(arm="pace")), ("native", dict(fit_sha256="bad")),
            ("pace", dict(receipt_sha256="b"*64)), ("native", dict(market_blind=True)),
            ("pace", dict(market_blind=True, quote_sha256=None)),
        ]:
            with self.subTest(key=key, fields=fields):
                row = self.row()
                row[key].update(fields)
                with self.assertRaises(ValueError):
                    paired_contract(row, self.receipts(row))
        for fields in (dict(neutral=0), dict(date="2026-12-15"), dict(home_id=True)):
            row = dict(self.row(), **fields)
            with self.assertRaises(ValueError):
                paired_contract(row, self.receipts(row))

    def test_clocks_and_market_blind_parent(self):
        early = dict(cutoff="2026-12-14T15:00:00Z", writer="2026-12-14T15:30:00Z")
        for key, fields in [
            ("native", early), ("pace", early), ("native", dict(writer="2026-12-14T20:00:00Z")),
            ("pace", dict(cutoff="2026-12-14T16:00:30Z")),
            ("quote", dict(retrieved="2026-12-14T15:59:00Z")),
            ("quote", dict(retrieved="2026-12-14T17:00:01Z")),
        ]:
            with self.subTest(key=key, fields=fields):
                row = self.row()
                row[key].update(fields)
                with self.assertRaises(ValueError):
                    paired_contract(row, self.receipts(row))
        row = self.row()
        row["native"].update(early, market_blind=True, quote_sha256=None)
        self.assertEqual(paired_contract(row, self.receipts(row))["native_side"], 1)
        row["cutoff"] = row["start"]
        with self.assertRaises(ValueError):
            paired_contract(row, self.receipts(row))

    def test_verified_pair_and_final_required(self):
        row = self.settled()
        proof = self.frozen([row])
        self.assertEqual(paired_metrics([row]), {})
        for digest in proof:
            partial = proof.copy()
            del partial[digest]
            self.assertEqual(paired_metrics([row], partial), {})
        with self.assertRaisesRegex(ValueError, "DUPLICATE_EVENT"):
            paired_metrics([row, row], proof)
        for key, value in (("home_line", -4.5), ("native_side", -1), ("neutral", True)):
            self.assertEqual(paired_metrics([dict(row, **{key: value})], proof), {})
        row["result"]["actual_home_margin"] = -5
        self.assertEqual(paired_metrics([row], proof), {})

    def test_unresolved_spreads_do_not_count_in_any_group(self):
        decided = [self.settled(), self.settled(2, margin=2)]
        expected = paired_metrics(decided, self.frozen(decided))
        self.assertEqual(expected["all"], dict(n=2, native=2, pace=1, home=1, underdog=1))
        self.assertEqual(set(expected), {"all", "agree", "disagree", "neutral", "non_neutral", "day:2026-12-14"})
        invalid = [self.settled(3, margin=3, line=-3), self.settled(3, line=-5)]
        for key, values in {
            "home_line": (float("nan"), float("inf"), -float("inf"), None, True, "3", 0, -3.25),
            "native_side": (True, 1.0, 0, -2), "pace_side": (False, -1.0, 0),
            "neutral": (None, 1), "designated_home_side": (-1, True),
            "underdog_side": (1, True), "status": ("NOT_FINAL",),
        }.items():
            invalid.extend(dict(self.settled(3), **{key: value}) for value in values)
        for key, values in {
            "actual_home_margin": (float("nan"), float("inf"), -float("inf"), None, True, "3", 0, 3.5),
            "status": ("VOID", "NOT_FINAL", "POSTPONED", None), "void": (True, 0, None),
            "event_id": ("CBB:99",), "home_id": ("2",), "settlement": ("REGULATION",),
            "start": ("2026-12-14T19:05:00Z",),
        }.items():
            for value in values:
                row = self.settled(3)
                row["result"][key] = value
                invalid.append(row)
        for key in ("void", "actual_home_margin", "status"):
            row = self.settled(3)
            del row["result"][key]
            invalid.append(row)
        for index, row in enumerate(invalid):
            with self.subTest(index=index):
                proof = self.frozen(decided + [row])
                self.assertEqual(paired_metrics([row], proof), {})
                self.assertEqual(paired_metrics(decided + [row], proof), expected)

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
