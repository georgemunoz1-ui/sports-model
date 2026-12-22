import unittest
from . import mixed as m


class MixedTests(unittest.TestCase):
    def setUp(self):
        self.g=dict(league='CBB',hid='20',aid='200',neutral=False,id='99')
        self.members={str(i) for i in range(21)}
        self.observed=m._clock('2026-10-05T20:00Z')
        self.hist={}
        for i in range(21):
            for n in range(3):
                self.hist[f'd{i}-{n}']=(str(i),str((i+n+1)%21),70+i,60+n,False,'2026-09-10T00:00Z')
            for n in range(2):
                self.hist[f'm{i}-{n}']=(str(i),str(i+100),70+i,60+n,False,'2026-09-20T00:00Z')

    def fit(self):
        return m._fit(self.hist,self.members,self.g,self.observed)

    def test_law(self):
        law,trace=self.fit()
        self.assertAlmostEqual(sum(p for h,a,p in law),1.)
        self.assertEqual((trace['comparable_hosts'],trace['mixed_finals']),(20,40))
        self.assertFalse(trace['visitor_specific_rating'])
        self.g.update(quote={'home_ml':1000})
        self.hist['extra']=('1','200',156,43,False,'2026-09-18T00:00Z')
        self.assertEqual(law,self.fit()[0])

    def test_scope(self):
        for bad in (dict(aid='1'),dict(league='NBA'),dict(neutral=True),dict(id='m1-0')):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                m._fit(self.hist,self.members,dict(self.g,**bad),self.observed)
        self.hist['extra']=('1','250',76,43,False,'2026-10-06T00:00Z')
        with self.assertRaises(ValueError):
            self.fit()
