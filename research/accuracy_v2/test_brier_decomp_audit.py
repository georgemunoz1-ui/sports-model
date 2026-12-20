"""Run with python -m unittest research.accuracy_v2.test_brier_decomp_audit."""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from .brier_decomp_audit import (
    BrierDecomposition, brier_decomposition, format_report, load_paired_csv, main,
)


class TestBrierDecompositionAudit(unittest.TestCase):
    def test_exact_murphy_identity_discrete_bin_probs(self):
        d = brier_decomposition([.25]*4 + [.75]*4, [0,0,0,1,1,1,1,0])
        self.assertEqual((d.n, d.base_rate, d.uncertainty), (8, .5, .25))
        self.assertEqual((d.reliability, d.resolution, d.bin_correction), (0, .0625, 0))
        self.assertAlmostEqual(d.brier, d.reliability-d.resolution+d.uncertainty, 12)

    def test_bin_edge_cases_zero_and_one(self):
        d = brier_decomposition([0, .0999, .9, 1], [0,0,1,1])
        self.assertEqual([(b.bin_idx, b.n) for b in d.bins], [(0,2),(9,2)])
        self.assertAlmostEqual(d.resolution, d.uncertainty, 12)

    def test_within_bin_covariance(self):
        for y, correction in (([0,1], -.09), ([1,0], .11)):
            d = brier_decomposition([.1,.3], y, n_bins=2)
            self.assertAlmostEqual(d.bin_correction, correction)
            self.assertAlmostEqual(d.within_variance, .01)
            self.assertAlmostEqual(d.within_variance-2*d.within_covariance, correction)
            self.assertAlmostEqual(d.brier, d.reliability-d.resolution+d.uncertainty+correction)
        self.assertIn("bin sensitive", format_report("ATS", d, brier_decomposition([.2,.2], y, n_bins=2)))

    def test_validation_errors(self):
        for p,y,k in (([.5],[1],1), ([],[],2), ([.5],[1,0],10), ([.5],[1],0), ([.5],[.5],2),
                      ([float("nan")],[0],2), ([1.1],[0],2), ([-.1],[0],2)):
            with self.assertRaises(ValueError):
                brier_decomposition(p,y,n_bins=k)

    def test_load_paired_csv_filtering(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"paired.csv"
            header = "market,model_prob,market_prob,outcome\n"
            path.write_text(header+"ats,.55,.52,1\n ATS ,.48,.50,0\nATS,.60,.55,\n"
                            "ATS,.52,.50,0.5\nATS,,, PuSh \n  total  ,.58,.51,1\n"
                            "Totals,.45,.44,0\nML,.70,.68,1\nPROP,.2,.4,1\n")
            self.assertEqual(load_paired_csv(path,"ATS"), ([.55,.48],[.52,.50],[1,0]))
            self.assertEqual(load_paired_csv(path," total "), ([.58,.45],[.51,.44],[1,0]))
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["--csv",str(path),"--bins","10"]), 0)
            self.assertEqual(output.getvalue().count("BSS vs Market"), 3)
            for bad in ("ATS,nan,.4,1", "ATS,.3,.4,wrong", "ATS,.3,.4", "ATS,.3,.4,2"):
                path.write_text(header+bad)
                with self.assertRaises(ValueError):
                    load_paired_csv(path, "ats")

    def test_reliability_dominated_verdict(self):
        mod = BrierDecomposition(800,.5,.258,.012,.004,.25,[])
        ref = BrierDecomposition(800,.5,.250,.002,.002,.25,[])
        self.assertIn("RELIABILITY-DOMINATED", format_report("ATS",mod,ref))

    def test_resolution_dominated_verdict(self):
        mod = BrierDecomposition(800,.5,.258,.003,.002,.25,[])
        ref = BrierDecomposition(800,.5,.250,.003,.010,.25,[])
        self.assertIn("RESOLUTION-DOMINATED", format_report("TOTAL",mod,ref))

    def test_mixed_parity_verdict(self):
        d = BrierDecomposition(800,.5,.250,.004,.004,.25,[])
        self.assertIn("MIXED / PARITY", format_report("ATS",d,d))
        perfect = brier_decomposition([0,1],[0,1])
        self.assertIn("undefined", format_report("ML",perfect,perfect))
