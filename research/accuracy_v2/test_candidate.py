"""Synthetic prospective registry and training isolation checks."""
import json
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from . import candidate as c, forward_qualification as f, test_forward_qualification as fixtures
from .test_selection import sample, side
from .select_pick import select_pick_lambda
from .oos_audit import run_oos_lambda_audit


class Candidates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.helper = fixtures.ForwardTests()
        grades,_ = self.helper._fixture(self.root,[.54],linked=False)
        self.grade = grades[0]
        (self.root/"selection_ledger.jsonl").write_text("")
        self.path = self.root/"market_products/receipts"/(self.grade["grade_id"]+".json")
        self.body = json.loads(self.path.read_bytes())
        self.r = self.body["contract"]
        self.stamp = self.body["registered_at_utc"]

    def test_rule_and_authority(self):
        for p, expected in [(.54,True),(.46,True),(.53999,False),(.46001,False),
                            (.61999,True),(.38,False),(.62,False),(.62001,False)]:
            r = dict(self.r,probabilities=dict(win=p,loss=1-p,push=0))
            frozen = c.freeze(r,self.stamp,"v1")
            self.assertEqual("research_selection" in frozen,expected)
            self.assertNotIn("research_selection",r)
        for change in [dict(status="FIT_QUARANTINE"),dict(quarantined=True),
                       dict(sportsbook_terms_verified=False),dict(certified_calibration_eligible=False),
                       dict(disposition="RESEARCH"),dict(official_units=1),
                       dict(quote=dict(self.r["quote"],executable=False))]:
            r = dict(self.r,**change)
            self.assertIs(c.freeze(r,self.stamp,"v1"),r)
        for stamp in ["2026-12-21T07:59Z","2026-12-21T16:02Z","2026-12-21T20:00Z"]:
            self.assertIs(c.freeze(self.r,stamp,"v1"),self.r)
        row = side()
        self.assertNotEqual(select_pick_lambda(**dict(row,model_version="v2")).disposition,"SELECT")

    def test_pairing_and_immutable_rule(self):
        frozen = c.freeze(self.r,self.stamp,"v1")
        self.body["contract"] = frozen
        self.path.write_bytes(c.encode(self.body))
        digest = sha256(self.path.read_bytes()).hexdigest()
        self.grade["receipt_sha256"] = digest
        (self.root/"market_products/grades.jsonl").write_bytes(c.encode(self.grade))
        self.assertEqual(self.helper._read(self.root,[])["eligible_including_training"],0)
        for _ in range(2):
            c.persist(self.root,frozen,digest)
        report = self.helper._read(self.root,[])
        self.assertEqual(report["eligible_including_training"],1,report)
        bucket, = report["tracks"]["CBB"]["ML"]["buckets"]
        self.assertEqual((bucket["model_version"],bucket["n_picks"]),("v1",0))
        self.assertFalse(bucket["passes_oos"])
        self.assertFalse(report["action_authority"])
        self.assertEqual(report["official_units"],0)
        path = self.root/c.LEDGER
        item = json.loads(path.read_bytes())
        for change in [dict(rule="changed"),dict(model_version="v2"),dict(official_units=1)]:
            path.write_bytes(c.encode(dict(item,**change)))
            self.assertEqual(self.helper._read(self.root,[])["status"],"INVALID_LEDGER")

    def test_only_prior_resolved_candidates_by_version(self):
        rows = [dict(sample(d),disposition=c.CLASS) for d in (21,22,23)]
        rows.extend([dict(sample(20),disposition=c.CLASS),
                     dict(sample(24),disposition="RESEARCH"),
                     dict(sample(25),disposition="SELECT"),
                     dict(sample(26),disposition=c.CLASS,model_version="v2")])
        eligible,_ = f._partition(rows,f.Counter())
        self.assertEqual(len(eligible),4)
        stats,pred = run_oos_lambda_audit(eligible,first_test_date=c.START,prospective=True,n_boot=99)
        self.assertEqual([p["train_rows"] for p in pred],[1,2])
        self.assertEqual([s["n_picks"] for s in stats],[2,0])
        self.assertEqual(stats[0]["training_only_dates"],["2026-12-21"])
        self.assertEqual(stats[0]["unavailable_dates"],[])
        self.assertEqual(f._matrix(eligible,prospective=True)[1],28)
