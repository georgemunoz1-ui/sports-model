import json,sys,tempfile,unittest
from pathlib import Path

import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import slate_draws as d

class Paired(unittest.TestCase):
    def test_pre_cutoff_final_only(self):
        t='2026-12-19T00:01:00Z'
        sched={'events':[dict(id=str(i),date=t if i!=3 else '2026-12-21T12:01:00Z',
                season={'year':2026},seasonType={'type':2 if i!=4 else 3},
                competitions=[dict(status={'type':{'name':'STATUS_FINAL','completed':i!=2}},
                   competitors=[{'homeAway':s,'id':j,'score':{'value':j}} for j,s in enumerate(['home','away'])])])
                   for i in range(5)]}
        receipt={'retrieved':'2026-12-20T01:00:00Z'}
        h=d.clean(sched,receipt,2026,{'1'},d.stamp('2026-12-21T00:00:00Z'))
        self.assertEqual(h,{'0':('0','1',0,1,False,t)})
        with self.assertRaises(ValueError):
            d.clean(sched,receipt,2026,set(),d.stamp(t))

    def test_invariant_blind(self):
        data=[('A','B',63+i,58+i%4,False,'') for i in range(25)]
        fit=d.fit('CBB',data,{'A','B'})
        g=dict(hid='A',aid='B',id='101',neutral=False,league='CBB',start='2030-01-01T00:00:00Z')
        with tempfile.TemporaryDirectory() as dd:
            root=Path(dd)
            a=d.simulate(g,fit,'hist',root)
            b=d.simulate(dict(g,quote={'spread':24},score=140),fit,'hist',root/'b')
            self.assertEqual(a['sha256'],b['sha256'])
            with np.load(root/a['draws']) as f:
                self.assertEqual(len(f['home']),150000)
                self.assertTrue(np.all(f['home']!=f['away']))
            with self.assertRaises(FileExistsError):
                d.simulate(g,fit,'hist',root)
            with self.assertRaises(ValueError):
                fit(dict(g,hid='X'))

    def test_ties_and_pooling(self):
        data=[('1','2',17+i%5,17,False,'') for i in range(32)]
        for league in d.PATHS:
            game=dict(hid='1',aid='2',neutral=True)
            _,x,_,s=d.fit(league,data,{'1'})(game)
            self.assertEqual(bool(np.any(x[:,0]==x[:,1])),league in {'NFL','MLS'})
            self.assertEqual(s,['away'] if league=='CBB' else [])

    def test_weighted_mass(self):
        x=np.array([[1,2],[1,2],[1,2],[2,1]])
        p=d.tilt(x,[1.25,1.75])
        self.assertAlmostEqual(p[x[:,0]==1].sum(),.75)
