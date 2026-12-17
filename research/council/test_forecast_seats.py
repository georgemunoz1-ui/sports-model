import unittest
from research.council.forecast_seats import run_seats, probability, reconstruct

class ForecastSeatsTests(unittest.TestCase):
    def test_hold(self):
        self.assertEqual(run_seats({"status":"HOLD"})["status"],"HOLD")
    def test_invalid_probability(self):
        for x in (-1,2,float("nan"),float("inf")):
            with self.assertRaises(ValueError):
                probability(x)
    def test_invalid_distribution(self):
        with self.assertRaises(ValueError):
            reconstruct(0,1,1,0)
    def test_market_blind(self):
        row=dict(status="FORECAST_GENERATED",home_score=80,away_score=70,home_spread=-9.5,market_total=150,home_win=.8,ats_win=.52,total_win=.5,shadow_margin=10,shadow_home_win=.79,margin_p10=-5,margin_p90=25,total_p10=130,total_p90=170)
        a=run_seats(row)
        b=run_seats(dict(row,market_home_win=.99,market_home_cover=.01,market_over=.99))
        self.assertEqual(a,b)
        self.assertFalse(a["independent"])
        self.assertEqual(a["official_units"],0)
        self.assertEqual(len(a["seats"]),4)

if __name__=="__main__":
    unittest.main()
