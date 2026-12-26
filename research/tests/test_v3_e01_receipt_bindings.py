import unittest
from scripts.audit_v3_e01_receipt_bindings import corrected_center,residual,chronology
class E01BindingTests(unittest.TestCase):
    def test_polarity(self):
        for actual,forecast in ((110.,100.),(90.,100.),(100.,100.),(-8.,-3.)):
            e=residual(actual,forecast)
            self.assertEqual(e,-(forecast-actual))
            self.assertEqual(corrected_center(forecast,e),actual)
        self.assertAlmostEqual(corrected_center(220.,-1.8643),218.1357)
    def test_nonfinite_refusal(self):
        with self.assertRaises(ValueError):residual(float("nan"),100.)
        with self.assertRaises(ValueError):corrected_center(100.,float("inf"))
    def test_exact_earlier_only_order(self):
        p,f,s,r,n=[f"2026-01-0{i}T00:00:00Z" for i in range(1,6)]
        self.assertTrue(chronology(p,f,s,r,n))
        self.assertTrue(chronology(f,f,s,r,n))
        self.assertFalse(chronology(s,f,s,r,n))
        self.assertFalse(chronology(p,s,s,r,n))
        self.assertFalse(chronology(p,f,s,f,n))
        self.assertFalse(chronology(p,f,s,r,r))
        self.assertFalse(chronology(None,f,s,r,n))
        self.assertFalse(chronology("2026-01-01",f,s,r,n))
if __name__=="__main__":unittest.main()
