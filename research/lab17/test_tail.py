import unittest
import numpy as np
from tail import gate,law

class TestPFV04(unittest.TestCase):
    def test_lattice(self):
        a=np.tile(np.r_[np.arange(-25,0),np.arange(1,26)],2000)
        for b in (a,a[:-1],a.astype(float),np.ones_like(a),np.where(a==1,0,a)):
            with self.assertRaises(ValueError):gate(b)
        a[1]=3
        self.assertEqual(len(gate(a)[0]),50)
        for k in [-2,-1,1,2]:
            with self.assertRaises(ValueError):gate(np.where(a==k,3,a))
    def test_symmetry(self):
        x=np.array([-28.,0.,28.])
        u,v,_=law([.2,14,1,10,2,1,8],x,72,70,2)
        self.assertAlmostEqual(u[0],-u[2])
        self.assertGreater(u[2],28)
        self.assertEqual(v[2],162)
