"""Synthetic receipt controls plus hosted canonical readback."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from hashlib import sha256
from pathlib import Path

from . import forward_qualification as f
from .empirical import ROOT
from .test_selection import sample


class ForwardTests(unittest.TestCase):
    def test_unique_issues_and_family(self):
        a = sample(21)
        rows = [sample(20), a, dict(a, snapshot_hash="later",issued_at=a["date"]+"T16:01Z"),
                dict(a,model_id="other"), dict(a,settlement_id="other"),
                dict(a,league="NBA"), sample(21,"TOTAL")]
        matrix, count = f._matrix(rows)
        self.assertEqual((len(matrix),count),(9,29))
        b = matrix["NFL"]["ML"]["buckets"]
        self.assertEqual(len(b),3)
        self.assertEqual(sum(item["revisions"] for item in b),1)
        self.assertTrue(all(item["n_picks"] == item["n_games"] == 1 for item in b))
        self.assertFalse(any(item["passes_oos"] for item in b))
        self.assertEqual(matrix["NBA"]["ML"]["buckets"][0]["remaining_games"],99)
        self.assertEqual(matrix["CFB-FBS"]["TOTAL"]["buckets"],[])
        self.assertEqual(f._track("CFB","cfb.fcs.ridge"),"CFB-FCS")
        with self.assertRaises(ValueError):
            f._track("CFB","unscoped")

    def test_all_gates_strict(self):
        s = dict(model_id="x", settlement_id="full", n_picks=200, n_games=200, n_dates=40,
                 revisions=0,lam_hat=.2,lam_fold_ci_lo=.01,brier_d_ci_hi=-.001,
                 oos_brier_delta=-.01,p_value=.0001,unavailable_dates=[])
        self.assertTrue(f._bucket(s, True)["passes_oos"])
        self.assertFalse(f._bucket(s, False)["passes_oos"])
        for change in (dict(n_games=99),dict(n_picks=199,n_games=199),dict(lam_fold_ci_lo=0),
                       dict(brier_d_ci_hi=0),dict(unavailable_dates=["2026-12-21"])):
            self.assertFalse(f._bucket(dict(s,**change),True)["passes_oos"])

    def test_receipt_and_settlement(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for name in ("ledger","selection_ledger"):
                (root/(name+".jsonl")).write_text("")
            (root/"nfl_products/grades").mkdir(parents=True)
            folder = root/"market_products"
            for name in ("sources","receipts"):
                (folder/name).mkdir(parents=True)
            sha = sha256(b"test quote").hexdigest()
            source = folder/"sources"/(sha+".json")
            source.write_bytes(b"test quote")
            q = dict(side="HOME",product="margin",line=-1.5,settlement="FULL_GAME_INCLUDING_OVERTIME",
                     american_odds=-110,opposite_american_odds=-110,home="ABC",away="DEF",
                     observed="2026-12-19T15:59Z",retrieved="2026-12-19T15:59Z",
                     event_start="2026-12-19T20:00Z",clock_basis="OBSERVED",
                     executable=True,expires_at="2026-12-19T16:02Z",source_sha256=sha)
            match = dict(event_id="CBB:1",league="CBB",home_team=q["home"],away_team=q["away"],
                         start_time_utc=q["event_start"])
            receipt = dict(match,action_authority=False,official_units=0,model_id="m",quote=q,
                           certified_calibration_eligible=True,sportsbook_terms_verified=True,
                           probabilities=dict(win=.7,push=0,loss=.3))
            body = json.dumps(dict(contract=receipt,registered_at_utc="2026-12-19T16:00Z")).encode()
            (folder/"receipts"/("a"*64+".json")).write_bytes(body)
            final = dict(match,status="FINAL",score_period="FULL_GAME",home_score=72,away_score=70,
                         fetched_at_utc="2026-12-19T23:01Z")
            g = dict(action_authority=False,grade_id="a"*64,receipt_sha256=sha256(body).hexdigest(),
                     event_id="CBB:1",quote=q,outcome="WIN",result_source=final,graded_at_utc="2026-12-19T23:02Z")
            p = folder/"grades.jsonl"
            p.write_text(json.dumps(g))
            status = f.report(root)
            self.assertEqual(status["eligible_including_training"],0,status["errors"])
            self.assertEqual(status["tracks"]["CBB"]["ATS"]["excluded"],{"QUARANTINE_12PP":1})
            p.write_text(json.dumps(dict(g,outcome="LOSS")))
            self.assertEqual(f.report(root)["status"],"INVALID_LEDGER")
            p.write_text(json.dumps(g))
            source.write_bytes(b"tamper")
            self.assertEqual(f.report(root)["status"],"INVALID_LEDGER")

    def _fixture(self, root, probs, *, linked=True):
        (root/"ledger.jsonl").write_text("")
        (root/"nfl_products/grades").mkdir(parents=True)
        folder = root/"market_products"
        for name in ("sources","receipts"):
            (folder/name).mkdir(parents=True)
        sha = sha256(b"synthetic quote").hexdigest()
        (folder/"sources"/(sha+".json")).write_bytes(b"synthetic quote")
        grades, links = [], []
        for i, p in enumerate(probs):
            uid, decision = f"{i:064x}", f"{i+1000:064x}"
            q = dict(side="HOME", product="moneyline", line=None, settlement="FULL_GAME_INCLUDING_OVERTIME",
                     american_odds=-110, opposite_american_odds=-110, home="ABC", away="DEF",
                     observed="2026-12-21T15:59Z", retrieved="2026-12-21T15:59Z",
                     event_start="2026-12-21T20:00Z", clock_basis="OBSERVED",
                     executable=True, expires_at="2026-12-21T16:02Z", source_sha256=sha)
            match = dict(event_id=f"CBB:{i}",league="CBB",home_team=q["home"],away_team=q["away"],
                         start_time_utc=q["event_start"])
            receipt = dict(match,action_authority=False,official_units=0,model_id="m",quote=q,
                           certified_calibration_eligible=True,sportsbook_terms_verified=True,
                           probabilities=dict(win=p,push=0,loss=1-p))
            if linked:
                receipt["research_selection"] = dict(decision_id=decision,disposition="SELECT",
                                                     decision_at_utc="2026-12-21T15:59:30Z")
            body = json.dumps(dict(contract=receipt,registered_at_utc="2026-12-21T16:00Z")).encode()
            (folder/"receipts"/(uid+".json")).write_bytes(body)
            final = dict(match,status="FINAL",score_period="FULL_GAME",home_score=72,away_score=70,
                         fetched_at_utc="2026-12-21T23:01Z")
            grades.append(dict(action_authority=False,grade_id=uid,receipt_sha256=sha256(body).hexdigest(),
                               event_id=match["event_id"],quote=q,outcome="WIN",result_source=final,
                               graded_at_utc="2026-12-21T23:02Z"))
            links.append(dict(receipt_sha256=sha256(body).hexdigest(),decision_id=decision,
                              event_id=match["event_id"],decision_class="SELECT",action_authority=False))
        (folder/"grades.jsonl").write_text("".join(json.dumps(g)+"\n" for g in grades))
        (root/"selection_ledger.jsonl").write_text("".join(json.dumps(x)+"\n" for x in links))
        return grades, links

    def _read(self, root, diagnostics):
        with patch.object(f,"datetime") as clock:
            clock.now.return_value = f.instant("2026-12-22T04:00Z")
            return f.report(root, diagnostics)

    def test_select_only_at_both_boundaries(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            # Even a mistaken SELECT stamp must not override either inclusive boundary.
            self._fixture(root, [.61999]*40 + [.62, .38]*80)
            diagnostics = []
            result = self._read(root, diagnostics)
            self.assertFalse(result["errors"],result["errors"])
            self.assertEqual((result["diagnostic_n_picks"],result["diagnostic_n_games"]),(200,200))
            self.assertEqual(sum(r["disposition"]=="QUARANTINE_12PP" for r in diagnostics),160)
            self.assertEqual(result["monitored_selects"],40)
            self.assertEqual(result["eligible_including_training"],0)
            self.assertEqual(result["tracks"]["CBB"]["ML"]["buckets"],[])
            # Independent floor regression on the 40 surviving paper decisions only.
            matrix,_ = f._matrix([r for r in diagnostics if r["disposition"]=="SELECT"])
            bucket, = matrix["CBB"]["ML"]["buckets"]
            self.assertEqual((bucket["n_picks"],bucket["n_games"]),(40,40))
            self.assertFalse(bucket["gates"]["n_picks"])
            self.assertFalse(bucket["gates"]["n_games"])
            self.assertFalse(bucket["passes_oos"])

    def test_join_binding_and_duplicates(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            grades, links = self._fixture(root, [.6])
            path = root/"selection_ledger.jsonl"
            path.write_text(json.dumps(dict(event_id="CBB:0", decision_class="SHADOW_SELECTED")))
            diagnostics = []
            self.assertEqual(self._read(root,diagnostics)["eligible_including_training"],0)
            self.assertEqual(diagnostics[0]["disposition"],"MISSING_SELECTION_LINK")
            for items in (links*2,[dict(links[0],event_id="CBB:1")],
                          [dict(links[0],decision_class="BLOCKED")]):
                path.write_text("\n".join(map(json.dumps,items)))
                self.assertEqual(self._read(root,diagnostics)["status"],"INVALID_LEDGER")
                self.assertEqual(len(diagnostics),1)
            path.write_text(json.dumps(links[0]))
            folder = root/"market_products"
            uid = "f"*64
            (folder/"receipts"/(uid+".json")).write_bytes(
                (folder/"receipts"/(grades[0]["grade_id"]+".json")).read_bytes())
            (folder/"grades.jsonl").write_text(json.dumps(grades[0])+"\n"+json.dumps(dict(grades[0],grade_id=uid)))
            self.assertIn("DUPLICATE_RECEIPT",self._read(root,diagnostics)["errors"][0])
            self.assertEqual(len(diagnostics),1)
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            self._fixture(root,[.6],linked=False)
            self.assertEqual(self._read(root,[])["eligible_including_training"],0)

    def test_quarantine_blocks_sibling_markets_and_revisions(self):
        ml = dict(sample(21),disposition="SELECT")
        ats = dict(sample(21,"ATS"),disposition="SELECT",model_prob=.73,snapshot_hash="ats")
        first = dict(sample(22),disposition="MISSING_SELECTION_LINK")
        later = dict(first,issued_at="2026-12-22T16:01Z",snapshot_hash="later",disposition="SELECT")
        rows, diagnostics = f._partition([ml,ats,later,first],f.Counter())
        self.assertEqual(rows,[])
        self.assertEqual(sorted(r["disposition"] for r in diagnostics),
                         ["FIT_QUARANTINE","MISSING_SELECTION_LINK","QUARANTINE_12PP"])

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS")=="true","Hosted canonical evidence")
    def test_committed(self):
        report = f.report(ROOT/"data/grading/canonical")
        self.assertFalse(report["errors"],report["errors"])
        self.assertFalse(report["action_authority"])
        self.assertEqual(len(report["tracks"]),9)
        excluded = sum(sum(cell["excluded"].values()) for track in report["tracks"].values()
                       for cell in track.values())
        self.assertEqual(report["input_contracts"],excluded + report["eligible_including_training"])
        print("FORWARD_QUALIFICATION",json.dumps(report,allow_nan=False,sort_keys=True),flush=True)
