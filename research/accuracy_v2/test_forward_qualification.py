"""Synthetic receipt controls plus hosted canonical readback."""
import json
import os
import tempfile
import unittest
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
            self.assertEqual(status["eligible_including_training"],1,status["errors"])
            self.assertEqual(status["tracks"]["CBB"]["ATS"]["buckets"][0]["n_picks"],0)
            p.write_text(json.dumps(dict(g,outcome="LOSS")))
            self.assertEqual(f.report(root)["status"],"INVALID_LEDGER")
            p.write_text(json.dumps(g))
            source.write_bytes(b"tamper")
            self.assertEqual(f.report(root)["status"],"INVALID_LEDGER")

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
