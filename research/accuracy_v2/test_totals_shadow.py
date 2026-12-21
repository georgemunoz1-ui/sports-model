import unittest
from unittest.mock import patch
import json
from . import totals_shadow as s
from .test_selection import sample


def ledger():
    return [dict(sample(21 if i<100 else 22, "TOTAL"), event_id=str(i), snapshot_hash=str(i),
                 disposition=s.candidate.CLASS, outcome=i%2, model_prob=.43+.03*(i%6))
            for i in range(102)]


def fixtures():
    return [dict(event=str(i), sport="CBB", version="frozen", settlement="OT",
                 total_mean=140., actual_total=140+(-1)**i*(1+i//10),
                 abs_margin=i//10, pace=67, roster_uncertainty=0., fold=2022+i//100)
            for i in range(400)]


class ShadowTests(unittest.TestCase):
    def test_fold(self):
        r = ledger()
        a = s.conditional(r)
        cell, = a["tracks"]["NFL"]
        self.assertEqual((cell["n_held"], cell["scores"]["n"]), (100,2))
        self.assertFalse(a["action_authority"])
        for t in r:
            t["fair_prob"] = .48
        r[-1]["outcome"] ^= 1
        b = s.conditional(r)["tracks"]["NFL"][0]
        self.assertEqual(b["folds"],cell["folds"])
        self.assertEqual(b["predictions"][-1]["shadow"],cell["predictions"][-1]["shadow"])
        self.assertNotEqual(b["scores"]["market"], cell["scores"]["market"])

    def test_scope(self):
        for change in [dict(league="NHL"),dict(model_version="v2"),dict(settlement_id="REG"),
                       dict(disposition="QUARANTINE_12PP"),
                       dict(resolved_on="2026-12-22",resolved_at="2026-12-22T10:00Z")]:
            r = ledger()
            r[0].update(change)
            self.assertFalse(s.conditional(r)["tracks"]["NFL"][0]["predictions"])

    def test_under_and_revisions(self):
        r = ledger()
        r.append(dict(r[0], issued_at="2026-12-21T16:01Z",snapshot_hash="later"))
        a = s.conditional(r)["tracks"]["NFL"][0]
        self.assertEqual(a["folds"][-1]["n_train"],100)
        r[-2].update(side="under", outcome=0, model_prob=.42, fair_prob=.4)
        b = s.conditional(r)["tracks"]["NFL"][0]
        self.assertAlmostEqual(a["predictions"][-1]["shadow"],b["predictions"][-1]["shadow"])

    def test_quarantine_cannot_fill(self):
        rows = ledger()
        for r in rows[40:100]:
            r["disposition"]="FIT_QUARANTINE"
        self.assertFalse(s.conditional(rows)["tracks"]["NFL"][0]["predictions"])
        rows[0].pop("model_version")
        with self.assertRaises(ValueError):
            s.conditional(rows)

    def test_scale(self):
        r = fixtures()
        test = [dict(r[100],abs_margin=0), r[101]]
        out = s.point_scale(r[:100],test)
        self.assertLess(*out["total_sd"])
        for t in test:
            t.update(margin_sd=999,market_line=70,actual_total=180)
        self.assertEqual(out,s.point_scale(r[:100],test))
        opt = s.point_scale(r[:100],test,("abs_margin","pace","roster_uncertainty"))
        self.assertEqual(opt["slopes"][1:],[0.,0.])
        for change in [dict(fold=2022),dict(event="2"),dict(sport="NHL"),
                       dict(abs_margin=float("nan")),dict(version="other")]:
            with self.assertRaises(ValueError):
                s.point_scale(r[:100],[dict(test[0],**change)])

    def test_annual(self):
        r = fixtures()
        a = s.archive(r)
        r[120]["actual_total"] += 80
        b = s.archive(r)
        self.assertEqual(a[2023]["fit"],b[2023]["fit"])
        self.assertNotEqual(a[2023]["scores"],b[2023]["scores"])
        json.dumps(b,allow_nan=False)

    def test_execution_boundary(self):
        with patch.dict(s.os.environ, {"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(RuntimeError):
                s.hosted()
        self.assertEqual(set(s.conditional([])["no_candidates"]),set(s.TRACKS))

    def test_total_dispersion_uses_all_pairs_and_ignores_margin(self):
        x = s.np.array
        a = s._total_diagnostic(x([81,81,81,100]), x([59,59,59,60]), 150)
        b = s._total_diagnostic(x([90,100,110,120]), x([50,40,30,40]), 150)
        self.assertEqual(a,b)
        self.assertEqual(a["error"],5.)
        self.assertAlmostEqual(a["sd"]**2,75.)
        self.assertAlmostEqual(a["crps"],6.25)
        with self.assertRaises(ValueError):
            s._total_diagnostic(x([60]), x([61]), 130)

    def test_missing_cbb_inputs_held(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as d:
            report = s.cbb_dispersion(Path(d))
        self.assertEqual(report["audit"],"HOLD")
        self.assertFalse(report["promotion"])
        self.assertFalse(report["action_authority"])
