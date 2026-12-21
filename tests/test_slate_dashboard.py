import unittest
import numpy as np
from scripts.slate_dashboard import analytics, contract

class Card(unittest.TestCase):
    def test_multiplicity(self):
        q=dict(total=223.5,home_line=-2)
        a=analytics([116,111],[110,107],q,[44155,55845])
        b=analytics(np.repeat([116,111],[44155,55845]),np.repeat([110,107],[44155,55845]),q)
        self.assertEqual(a,b)
        self.assertEqual(a['markets']['OU'][0]['win'],.44155)
        self.assertEqual(sum(map(sum,a['grid'])),100000)

    def test_push(self):
        x=contract(.5,.1,.4,100,-110)
        self.assertAlmostEqual(x['roi'],.1)
        self.assertAlmostEqual(x['sd'],.89**.5)
        self.assertIsNone(contract(.7,.1,.2,None,None)['edge_pp'])

    def test_shapes(self):
        for soccer in [True,False]:
            x=analytics([10,11,12],[10,14,10],{},soccer=soccer)
            self.assertAlmostEqual(sum(s['win'] for s in x['markets']['ML']),1 if soccer else 2/3)
            for name,v in x['sweep'].items():
                self.assertEqual(len(v),17)
                for _,w,p,l in v:
                    self.assertAlmostEqual(w+p+l,1)
                self.assertEqual(v[8][1],x['markets'][name][0]['win'])
                self.assertIsNone(x['markets'][name][0]['roi'])
        with self.assertRaises(ValueError):
            analytics([2],[1,2],{})
