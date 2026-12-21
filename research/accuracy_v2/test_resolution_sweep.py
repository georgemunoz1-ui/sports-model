"""Offline regressions for retrospective diagnostics. No credential or data access."""
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from .diagnostics import conditional_resolution, resolution_star
from .murphy_psl import folds, murphy_decompose_psl, walk_forward_pav
from .resolution_attribution import leave_one_signal_in, market_increment, weight
from .run_resolution_sweep import band, main


def sample():
    return [dict(event_id=f"g{i}",model_prob=.8 if i%2 else .2,market_prob=.5,
                 date=f"2026-12-{21+i//4}",resolved_on=f"2026-12-{21+i//4}",outcome=i%2)
            for i in range(16)]


class ResolutionTests(unittest.TestCase):
    def test_pav_ties_and_reconciliation(self):
        a = murphy_decompose_psl([.1,.5,.5,.9],[0,1,0,1],list("abcd"),n_boot=0)
        b = murphy_decompose_psl([.1,.5,.5,.9],[0,0,1,1],list("abcd"),n_boot=0)
        self.assertEqual(a,b)
        self.assertEqual(a.n_blocks,3)
        self.assertEqual(a.singletons,2)
        self.assertEqual(a.auroc,.875)
        z = murphy_decompose_psl([.1,.3,.6,.7],[0,1,0,1],list("abcd"))
        self.assertNotEqual(z.correction,0)
        self.assertAlmostEqual(z.brier_raw,z.reliability-z.resolution_raw+z.uncertainty+z.correction)
        self.assertAlmostEqual(z.brier_isotonic,z.uncertainty-z.resolution_raw)

    def test_cluster_repeats_and_degenerate(self):
        one = murphy_decompose_psl([.5,.4],[1,1],["x","x"])
        self.assertIsNone(one.res_star_ci95)
        self.assertIsNone(one.auroc)
        json.dumps(asdict(one),allow_nan=False)
        args = ([.1,.2,.8,.9],[0,0,1,1],list("aabb"))
        a = murphy_decompose_psl(*args,n_boot=100)
        self.assertEqual(a.n_games,2)
        self.assertEqual(a.res_star_ci95,(0.,.25))
        self.assertEqual(a,murphy_decompose_psl(*args,n_boot=100))

    def test_fixed_penalty_and_invalid_input(self):
        y = [0,1]*50
        self.assertAlmostEqual(resolution_star([.5]*100,y),-.25/99)
        self.assertEqual(resolution_star(y,y),.25)
        for bad in (float("nan"),1.5,-.1,True):
            with self.assertRaises(ValueError):
                resolution_star([bad],[1])
            with self.assertRaises(ValueError):
                murphy_decompose_psl([.5],[bad],["x"])
        with self.assertRaises(ValueError):
            resolution_star([.3],[0,1])

    def test_gap_boundaries_and_signed_comparison(self):
        for p,expected in [(.54,"4-<12pp"),(.38,">=12pp"),(.62,">=12pp")]:
            self.assertEqual(band(dict(model_prob=p,market_prob=.5)),expected)
        rows = sample()
        self.assertNotIn("market_res",conditional_resolution(rows,{})["__all__"])
        for r in rows:
            r["outcome"] = 1-r["outcome"]
        stats = conditional_resolution(rows,{},market_key="market_prob")["__all__"]
        self.assertEqual(stats["signed_market_indep_res"],-.25)
        one = conditional_resolution(rows[:1],{},market_key="market_prob")["__all__"]
        self.assertIsNone(one["market_indep_dir"])
        rows[0]["market_prob"] = None
        self.assertEqual(conditional_resolution(rows,{},market_key="market_prob")["__all__"]["market_status"],
                         "UNPAIRED")

    def test_strict_dates_and_residuals(self):
        rows = sample()
        rows[0]["resolved_on"] = "2026-12-22"
        rows[1]["event_id"] = rows[4]["event_id"]
        self.assertEqual(next(folds(rows))[1],[2,3])
        self.assertEqual(walk_forward_pav(rows,"model_prob",2)["training_only"],4)
        self.assertEqual(weight([0,1],[0.,0.],[1.,1.],[1,0]),0.)
        self.assertAlmostEqual(weight([0,1],[1.,1.],[1.,1.],[1,0]),-1.)
        self.assertGreater(market_increment(rows,min_n=4)["brier_lift"],0)

    def test_test_labels_cannot_change_predictions(self):
        rows = sample()[:8]
        def native(r):
            self.assertNotIn("market_prob",r)
            self.assertNotIn("outcome",r)
            return r["model_prob"]
        def evaluate():
            return leave_one_signal_in(rows,{"native":native,"null":lambda r:.5},min_n=4)[0]
        a = evaluate()
        old = market_increment(rows,min_n=4)
        for r in rows[4:]:
            r["outcome"] = 1-r["outcome"]
        b = evaluate()
        self.assertEqual(a["added_by_test_rows"],b["added_by_test_rows"])
        self.assertLess(a["metrics"]["brier_raw"],b["metrics"]["brier_raw"])
        self.assertEqual(old["folds"],market_increment(rows,min_n=4)["folds"])
        self.assertAlmostEqual(a["delta"],a["res_star"]-a["baseline"]["resolution_penalized"])

    def test_cli_clock_missing_and_nondecisions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source,target = root/"input.csv",root/"results.json"
            source.write_text("event_id,model_prob,market_prob,outcome\na,.2,.3,0\nb,.2,.4,PUSH\n")
            args = ["--csv",str(source),"--output",str(target)]
            self.assertEqual(main(args),0)
            result = json.loads(target.read_bytes())
            self.assertEqual(result["excluded"],{"non_decision":1})
            self.assertFalse(result["qualification_eligible"])
            self.assertIsNone(next(iter(result["cells"].values()))["cohorts"]["all"]["build"])
            source.write_text(source.read_text()+"a,.6,.7,1\n")
            with self.assertRaises(ValueError):
                main(args)
