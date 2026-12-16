import unittest
import pandas as pd
import followup as f

class TailReview(unittest.TestCase):
    def test_role_uses_observed_n(self):
        n=pd.Series([6,8,8,12,12])
        self.assertEqual(list(f.role(pd.Series([0,2,4,9,12]),n)),[0,1,2,3,3])
        self.assertRaises(ValueError,f.role,n+1,n)

    def test_earlier_week_and_embargo(self):
        x=pd.DataFrame(dict(block=['2023_01','2023_02','2023_03'],
                    date=pd.to_datetime(['2023-09-10','2023-09-18','2023-09-19'])))
        self.assertEqual(len(f.earlier(x,'2023_03',pd.Timestamp('2023-09-20'))),1)
        self.assertEqual(len(f.earlier(x,'2023_03',pd.Timestamp('2023-09-24'))),2)

    def test_partial_pooling(self):
        x=pd.DataFrame(dict(direction=[0,0],market=['a','a'],role=[2,2],
                            position=['RB','RB'],miss=[0,1]))
        tables=f.rates(x)
        p,t=f.posterior(tables,[0,'a','RB',2],.5)
        self.assertEqual(t['role_n'],2)
        self.assertAlmostEqual(p,.5)
        q,t=f.posterior(tables,[1,'a','RB',2],.2)
        self.assertAlmostEqual(q,.2)
        self.assertEqual(t['direction_n'],0)

