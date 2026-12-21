from pathlib import Path
import tempfile
import sys
import unittest

import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import slate_reliability as sr


class TestReliability(unittest.TestCase):
    def setUp(self):
        self.g=dict(id='G', league='NFL', scheduled='2026-12-20T17:00Z',
                    total_clock='2026-12-20T16:40Z', OU='L', OU_call='Under 43',
                    final='Final', home_points='27', away_points='24',
                    OU_prob='.60', method='fixture', away='a', home='b', draw_hash='sha')
        self.s=dict(id='G', league='NFL', early='True', market='OU', result='L',
                    call='Under 43', side='Under', line='43', price='-110',
                    opposite_price='-110', book='fixture', captured='2026-12-20T16:55Z',
                    conditional_p='.60', fair='.5', brier='.36', market_brier='.25')

    def test_price_and_time(self):
        self.assertEqual(len(sr.decisions([self.g],[self.s])),1)
        for patch in [dict(early='False'),dict(result='P'),dict(price=''),
                      dict(opposite_price=''),dict(captured=self.g['scheduled'])]:
            self.assertFalse(sr.decisions([self.g],[dict(self.s,**patch)]))
        self.assertFalse(sr.decisions([dict(self.g,total_clock=self.g['scheduled'])],[self.s]))

    def test_bad_grade(self):
        with self.assertRaises(ValueError):
            sr.decisions([dict(self.g,home_points='10')],[self.s])

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            sr.decisions([self.g],[self.s,self.s])

    def test_boundaries(self):
        rows=[dict(league='NFL',market='OU',p=p,win=1) for p in (.5,.6,.7,1)]
        result=sr.reliability(rows)
        self.assertEqual([s['n'] for s in result['All']['OU']],[1,1,2,3])
        self.assertIsNone(result['NFL']['ML'][0]['rate'])

    def test_paired(self):
        a=np.array([3,4,4,4,5,6])
        b=np.array([3,3,3,3,3,6])
        v=sr.attribution(a,b,4,5,8)
        self.assertAlmostEqual(v['first'],1/9)
        self.assertAlmostEqual(v['fixed'],25/36)
        for x,y in [('forecast_first','line_second'),('line_first','forecast_second')]:
            self.assertAlmostEqual(v[x]+v[y],v['last']-v['first'])
        self.assertIsNone(sr.attribution(a,b,4,5,5))

    def test_hash(self):
        with tempfile.TemporaryDirectory() as dirname:
            path=Path(dirname)/'evidence'/'draws'
            path.mkdir(parents=True)
            np.savez(path/'G.npz',total=np.array([1,2]))
            with self.assertRaisesRegex(ValueError,'unbound'):
                sr.draws(Path(dirname),dict(id='G',sha256='bad',total_draws=2))


if __name__=='__main__':
    unittest.main()
