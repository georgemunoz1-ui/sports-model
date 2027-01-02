import unittest
from margin_shadow import correct
class Bias(unittest.TestCase):
    def setUp(self):
        self.rows=[dict(league='CBB',model='a',event=str(i),origin='registered_native',
            issued='2026-12-01T01:00Z',start='2026-12-01T02:00Z',final_available='2026-12-01T05:00Z',
            market_blind=True,margin=-22,final_margin=-26) for i in range(50)]
    def apply(self,m=22):
        return correct(self.rows,league='CBB',model='a',event='new',cutoff='2026-12-02T00:00Z',start='2026-12-02T01:00Z',margin=m)
    def test_symmetry(self):
        self.assertEqual(self.apply()['adjustment'],2)
        self.assertEqual(self.apply(-24)['adjustment'],-2)
    def test_scope(self):
        self.assertEqual(self.apply(19)['n'],0)
        self.rows[1]['model']='b'
        self.assertEqual(self.apply()['state'],'HOLD_HISTORY')
    def test_reject(self):
        for k,v in [('origin','proxy'),('market_blind',False),('event','new'),('event','1'),('final_available','2026-12-02T00:00Z'),('issued','2026-12-01T02:00Z')]:
            old=self.rows[0][k]
            self.rows[0][k]=v
            with self.assertRaises(ValueError):self.apply()
            self.rows[0][k]=old
