import math
from pathlib import Path
import unittest

from .grade import direction, score, paired, final, report, SEATS, verify, equivalent
from .independent import prior_model
from .models import TRACKS, ANALOG, FORM
from .freeze import POLICY, contract


class Evaluation(unittest.TestCase):
    def test_independent_prior(self):
        data = {str(i):('1','2',i%6+1,i%3,False,'earlier') for i in range(36)}
        for league in TRACKS:
            p=prior_model(data,'1','2',False,league)
            self.assertAlmostEqual(sum(w for _,_,w in p),1)
        with self.assertRaises(ValueError):
            prior_model(data,'1','3',False,'NBA')

    def test_zero_probability_and_draw(self):
        self.assertEqual(score([0.,1.],0),(1.,None))
        self.assertAlmostEqual(score([.2,.3,.5],2)[0],.19)
        self.assertAlmostEqual(score([.8,.2],0)[1],-math.log(.8))
        self.assertEqual(contract('MLS','ML',dict(home_ml=200,away_ml=200,draw_ml=200))['market'],[1/3]*3)

    def test_intersections(self):
        v={s:[.55,.45] for s in SEATS}
        cases=[(v,0),(v,'push'),(v,'pending'),({FORM:[.4,.6]},1)]
        a=paired(cases,SEATS)
        self.assertEqual([a[k] for k in ('frozen','graded','pushes','pending')],[3,1,1,1])
        self.assertAlmostEqual(a['scores'][FORM]['brier'],.45**2)
        same={'x':[.8,.2],'y':[.6,.4]}
        other={'x':[.8,.2],'y':[.3,.7]}
        tie={'x':[.5,.5],'y':[.4,.6]}
        self.assertFalse(direction('x','y',[same]*9+[other,tie])['flag_over_90'])
        self.assertTrue(direction('x','y',[same]*10+[other,tie])['flag_over_90'])

    def test_held_and_line_orientation(self):
        c={'arms':{a:dict(p=[.7,.3]) for a in SEATS[:-1]},'market':[.55,.45]}
        row=dict(id='4',league='NFL',cells=dict(ML=dict(c,line=None),ATS=dict(c,line=-3),OU=dict(c,line=37)))
        f=dict(schema='test',day='2026-12-21',run='4',summary={},rows=[row,dict(id='5',league='NBA',hold='LATE')])
        result=report(f,{('NFL','4'):(20,17)})
        self.assertEqual([v['outcome'] for v in result['ledger']],[0,'push','push','held','held','held'])
        for key,value in POLICY.items():
            self.assertEqual(result[key],value)
        self.assertFalse(result['automatic_promotion'])
        self.assertTrue(equivalent([.5],[.5+1e-16]))
        self.assertFalse(equivalent([.5],[.501]))

    def test_status_and_orientation(self):
        r=dict(league='NBA',start='2026-01-01T01:00Z',hid='2',aid='3',id='1',neutral=False)
        s=dict(league='NBA',captured='2026-01-01T04:00Z')
        sides=[dict(homeAway=k,team=dict(id=i),score=v) for k,i,v in [('away','3','98'),('home','2','100')]]
        status=dict(completed=True,state='post',name='STATUS_FINAL')
        e=dict(id='1',date=r['start'],competitions=[dict(neutralSite=False,competitors=sides)],status=dict(type=status))
        self.assertEqual(final(r,e,s),(100,98))
        self.assertIsNone(final(dict(r,hid='3',aid='2'),e,s))
        self.assertIsNone(final(r,e,dict(s,captured=r['start'])))
        status['completed']=False
        self.assertIsNone(final(r,e,s))

    def test_pinned_bytes(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            (path/'freeze.json').write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError,'untrusted freeze'):
                verify(path,'0'*64)
