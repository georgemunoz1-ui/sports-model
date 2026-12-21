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
                       dict(model_id="native.v2"),dict(disposition="RESEARCH"),dict(official_units=1),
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

    def test_candidate_quarantine_floors(self):
        """One earlier resolved training game, then 200 distinct test games."""
        from collections import Counter
        from unittest.mock import patch
        folder = self.root / "market_products"
        grades = []
        for i, p in enumerate([.59] + [.61999]*40 + [.62, .38]*80):
            day = "2026-12-21" if i == 0 else "2026-12-22"
            body = json.loads(json.dumps(self.body).replace("2026-12-21", day))
            uid, event = f"{i:064x}", f"CBB:{i}"
            contract = body["contract"]
            contract.update(event_id=event, probabilities=dict(win=p, loss=1-p, push=0))
            frozen = c.freeze(contract, body["registered_at_utc"], "v1")
            self.assertEqual("research_selection" in frozen, i <= 40)
            body["contract"] = frozen
            data = c.encode(body)
            (folder / "receipts" / (uid+".json")).write_bytes(data)
            digest = sha256(data).hexdigest()
            if "research_selection" in frozen:
                c.persist(self.root, frozen, digest)
            grade = json.loads(json.dumps(self.grade).replace("2026-12-21", day))
            grade.update(event_id=event, grade_id=uid, receipt_sha256=digest, quote=contract["quote"])
            grade["result_source"]["event_id"] = event
            grades.append(grade)
        (folder / "grades.jsonl").write_bytes(b"".join(c.encode(g)+b"\n" for g in grades))
        diagnostics = []
        with patch.object(f, "datetime") as clock:
            clock.now.return_value = f.instant("2026-12-24T04:00Z")
            report = f.report(self.root, diagnostics)
        self.assertEqual(report["errors"], [])
        test = [r for r in diagnostics if r["date"] == "2026-12-22"]
        self.assertEqual((len(test), len({r["event_id"] for r in test})), (200, 200))
        self.assertEqual(Counter(r["disposition"] for r in test),
                         {"QUAL_CANDIDATE": 40, "QUARANTINE_12PP": 160})
        self.assertEqual(report["eligible_including_training"], 41)
        bucket, = report["tracks"]["CBB"]["ML"]["buckets"]
        self.assertEqual(bucket["training_only_dates"], ["2026-12-21"])
        self.assertEqual((bucket["n_picks"], bucket["n_games"]), (40, 40))
        self.assertFalse(bucket["gates"]["n_picks"])
        self.assertFalse(bucket["gates"]["n_games"])
        self.assertFalse(bucket["passes_oos"])
        self.assertEqual((report["selection"], report["official_units"], report["action_authority"],
                          report["market_overlay"]), ("NO_PICK", 0, False, False))

    def test_candidate_mature_bucket_positive(self):
        """Positive control: 240 SELECT test games clear both floors upward."""
        from collections import Counter
        from unittest.mock import patch
        folder = self.root / "market_products"
        grades = []
        for i, p in enumerate([.59] + [.61999]*240):
            day = "2026-12-21" if i == 0 else "2026-12-22"
            body = json.loads(json.dumps(self.body).replace("2026-12-21", day))
            uid, event = f"{i:064x}", f"CBB:{i}"
            contract = body["contract"]
            contract.update(event_id=event, probabilities=dict(win=p, loss=1-p, push=0))
            frozen = c.freeze(contract, body["registered_at_utc"], "v1")
            self.assertTrue("research_selection" in frozen)
            body["contract"] = frozen
            data = c.encode(body)
            (folder / "receipts" / (uid+".json")).write_bytes(data)
            digest = sha256(data).hexdigest()
            c.persist(self.root, frozen, digest)
            grade = json.loads(json.dumps(self.grade).replace("2026-12-21", day))
            grade.update(event_id=event, grade_id=uid, receipt_sha256=digest, quote=contract["quote"])
            grade["result_source"]["event_id"] = event
            grades.append(grade)
        (folder / "grades.jsonl").write_bytes(b"".join(c.encode(g)+b"\n" for g in grades))
        diagnostics = []
        with patch.object(f, "datetime") as clock:
            clock.now.return_value = f.instant("2026-12-24T04:00Z")
            report = f.report(self.root, diagnostics)
        self.assertEqual(report["errors"], [])
        test = [r for r in diagnostics if r["date"] == "2026-12-22"]
        self.assertEqual((len(test), len({r["event_id"] for r in test})), (240, 240))
        self.assertEqual(Counter(r["disposition"] for r in test),
                         {"QUAL_CANDIDATE": 240})
        self.assertEqual(report["eligible_including_training"], 241)
        bucket, = report["tracks"]["CBB"]["ML"]["buckets"]
        self.assertEqual(bucket["training_only_dates"], ["2026-12-21"])
        self.assertEqual((bucket["n_picks"], bucket["n_games"]), (240, 240))
        self.assertTrue(bucket["gates"]["n_picks"])
        self.assertTrue(bucket["gates"]["n_games"])
        # Upward FLOOR path is the control here; passes_oos is deliberately
        # unasserted - full OOS approval needs outcome-controlled grades.

    def test_end_to_end_bootstrap_and_negative_control(self):
        # Same decisions in both synthetic worlds. Only final outcomes change.
        import copy
        from unittest.mock import patch
        folder = self.root/"market_products"
        grades = []
        for day in range(21,32):
            for i in range(20):
                body = json.loads(json.dumps(self.body).replace("2026-12-21",f"2026-12-{day}"))
                contract = body["contract"]
                uid = f"{day*100+i:064x}"
                event = f"CBB:{day*100+i}"
                contract["event_id"] = event
                p = .59 if day%2 else .60
                contract["probabilities"] = dict(win=p,loss=1-p,push=0)
                frozen = c.freeze(contract,body["registered_at_utc"],"v1")
                body["contract"] = frozen
                data = c.encode(body)
                (folder/"receipts"/(uid+".json")).write_bytes(data)
                digest = sha256(data).hexdigest()
                c.persist(self.root,frozen,digest)
                grade = json.loads(json.dumps(self.grade).replace("2026-12-21",f"2026-12-{day}"))
                grade.update(event_id=event,grade_id=uid,receipt_sha256=digest,quote=contract["quote"])
                grade["result_source"]["event_id"] = event
                grades.append(grade)
        for wins in (True,False):
            world = copy.deepcopy(grades)
            if not wins:
                for grade in world:
                    grade.update(outcome="LOSS")
                    grade["result_source"].update(home_score=68)
            (folder/"grades.jsonl").write_bytes(b"".join(c.encode(g)+b"\n" for g in world))
            with patch.object(f,"datetime") as clock:
                clock.now.return_value = f.instant("2027-01-02T04:00Z")
                report = f.report(self.root)
            self.assertEqual(report["errors"],[])
            self.assertEqual(report["eligible_including_training"],220)
            bucket, = report["tracks"]["CBB"]["ML"]["buckets"]
            self.assertEqual((bucket["n_picks"],bucket["n_games"]),(200,200))
            self.assertEqual(bucket["passes_oos"],wins)
            self.assertEqual((report["selection"],report["official_units"],report["action_authority"]),
                             ("NO_PICK",0,False))
