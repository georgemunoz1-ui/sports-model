import unittest
from settlement import counts
class Settlement(unittest.TestCase):
    def test_asymmetric_and_push(self):
        self.assertEqual(counts([[1,2],[3,4]],[('margin',0,True),('margin',.5,False),('total',1,False),('total',-1,True),('margin',2,True)]),[(3,5,2),(7,0,3),(1,5,4),(10,0,0),(0,0,10)])
    def test_invalid(self):
        for h in ([[0]],[[1.2]],[[-1]]):
            with self.assertRaises(ValueError):counts(h,[])
        for r in [('x',1,False),('margin',.25,True),('total',1,1)]:
            with self.assertRaises(ValueError):counts([[1]],[r])
