"""Synthetic evidence only. No model qualification or live action."""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np

from scripts import cfb_event_pins as pins, cfb_bowl_research as bowl, slate_draws, slate_dashboard

EVENT = dict(league='FBS',id='1',hid='10',aid='20',neutral=True,start='2026-12-21T19:30:00Z')
T = '2026-12-21T16:00:00Z'
U = '2026-12-21T17:00:00Z'


class Bowl(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root/'pins.sqlite'
        pins.initialize(self.db)

    def test_pin_both_axes_and_cutover(self):
        def add(t,history=1,score=17,marker=None):
            return pins.admit(self.db,EVENT,t,'test',{'a':history},[score],[24],marker)
        old=add(T)
        self.assertEqual(add(T),old)
        with self.assertRaises(FileExistsError):
            pins.initialize(self.db)
        for kwargs in [dict(history=2),dict(score=18),dict(marker={})]:
            with self.assertRaises(ValueError):
                add(U,**kwargs)
        new=dict(old,history_sha256=pins.digest({'a':2}))
        marker=dict(before=pins.digest(old),after=pins.digest(new),reason='source correction',recorded=U)
        with self.assertRaises(ValueError):
            add(U,2,18,marker)
        self.assertEqual(add(U,2,17,marker),new)
        with self.assertRaises(ValueError):
            add(T)
        with self.assertRaises(ValueError):
            add(U,3)
        with self.assertRaises(ValueError):
            add(EVENT['start'])

    def test_isolated_diagnostic(self):
        def source(t):
            events=[]
            for i in range(12):
                competitors=[dict(homeAway=role,id=team,score=dict(value=score)) for role,team,score in
                             [('home',t,14+i),('away',str(i+100),10+i%4)]]
                events.append(dict(id=t+str(i),season=dict(year=2026),seasonType=dict(type=2),
                              date='2026-11-01T00:00:00Z',competitions=[dict(competitors=competitors,
                              status=dict(type=dict(name='STATUS_FINAL',completed=True)))]))
            data=dict(team=dict(id=t),season=dict(year=2026),events=events)
            return slate_draws.packed(data),dict(sha256=pins.digest(data),retrieved=T)
        inputs={t:source(t) for t in ['10','20']}
        a=pins.diagnostic(self.db,EVENT,T,inputs)
        b=pins.diagnostic(self.db,dict(EVENT,quote={'home_line':3}),U,dict(inputs,unrelated=None))
        self.assertEqual(a,b)
        with self.assertRaises(ValueError):
            pins.diagnostic(self.db,EVENT,U,dict(inputs,**{'10':inputs['20']}))

    def test_no_auto_fallback(self):
        with patch.object(slate_draws,'fetch',side_effect=AssertionError):
            self.assertEqual(slate_draws.generate([EVENT,dict(EVENT,league='FCS',id='2')],self.root),{})
        game=dict(EVENT,quote={},home='h',away='a')
        result=slate_dashboard.build('2026-12-21',self.root,[game],{},{})
        self.assertEqual(result['paired'],0)
        row=json.loads((self.root/'card.json').read_bytes())['games'][0]
        self.assertNotIn('markets',row)
        self.assertEqual(row['disposition'],'CFB_OFFLINE_ONLY')
        with self.assertRaisesRegex(ValueError,'NOT_AUTHORIZED'):
            slate_dashboard.build('2026-12-21',self.root,[game],{'1':{}},{})

    def test_week(self):
        pins.check_week_scope([dict(week=12)])
        with self.assertRaisesRegex(ValueError, 'POSTSEASON_HOLD'):
            pins.check_week_scope([dict(week=2,season_type='postseason')])
        for phase,reason in [('postseason','POSTSEASON_WEEK_RESET'),('regular','REGISTERED_WEEK1'),('','UNVERIFIED')]:
            with self.assertRaisesRegex(ValueError,reason):
                pins.check_week_scope([dict(week=1,season_type=phase)])

    def cases(self):
        receipts={}
        def issue(ts, **kw):
            r=dict(kw,observed=ts,captured=ts)
            receipts[pins.digest(r)]='synthetic'
            return dict(record=r,source='synthetic')
        def team(i):
            return dict(points_for=22+i%10,points_allowed=18+i%15,optouts_verified=True,
                        portal_verified=True,qb_verified=True,offense_absent_share=i%5/10,
                        defense_absent_share=i%7/10,starting_qb_absent=i%6==1)
        cases=[]
        for i in range(32):
            t=datetime(2020,1,1,tzinfo=timezone.utc)+timedelta(days=i)
            at=lambda n:(t+timedelta(hours=n)).isoformat()
            g=dict(EVENT,id=str(i),start=at(3))
            case=issue(at(0),event=g,bowl=True,phase='POSTSEASON',teams={'10':team(i),'20':team(i+3)})
            case['cutoff']=at(1)
            end=issue(at(8),event=g,status='FINAL_INCLUDING_OT',home=30+i%14,away=12+(i*7)%15)
            line=dict(side='home',decimal=[1.91,1.91],line=0)
            close=issue(at(2),event=g,type='CLOSE',scope='FULL_GAME_INCLUDING_OT',ML=line,
                        ATS=dict(line,line=-3.5),TOTAL=dict(line,side='over',line=51.5))
            cases.append((case,end,close))
        return cases,receipts

    def test_walk_forward(self):
        cases,receipts=self.cases()
        out=bowl.walk_forward(self.db,cases[::-1],receipts)
        self.assertEqual(out['metrics']['ML_brier']['n'],2)
        self.assertEqual(out['metrics']['TOTAL_crps'],dict(n=0,mean_pair=None))
        self.assertFalse(out['approved'] or out['paired_screen_only'] or out['action_authority'])
        self.assertEqual(len(out['excluded']),30)
        self.assertEqual(len(out['rows']),6)
        with self.assertRaisesRegex(ValueError,'repeated'):
            bowl.walk_forward(self.db,cases[:1]*2,receipts)

    def test_exclusions(self):
        cases,receipts=self.cases()
        p=cases[-1][0]
        with self.assertRaisesRegex(ValueError,'insufficient'):
            bowl.simulate(self.db,p,[c[:2] for c in cases[:29]]+[cases[-1][:2]],receipts)
        late=dict(p,cutoff='2019-12-31T00:00:00Z')
        with self.assertRaisesRegex(ValueError,'late'):
            bowl.features(late,receipts)
        q=copy.deepcopy(p)
        q['record']['teams']['10']['optouts_verified']=False
        with self.assertRaisesRegex(ValueError,'unbound'):
            bowl.features(q,receipts)
        receipts[pins.digest(q['record'])]='synthetic'
        with self.assertRaisesRegex(ValueError,'personnel'):
            bowl.features(q,receipts)

    def test_market_cdf(self):
        a=np.array([0,0,1,1])
        self.assertEqual(bowl.crps(a,0,None),None)
        price=dict(support=[0,1],greater_first=[[2,2]],complete=True)
        self.assertEqual(bowl.crps(a,0,price),[.25,.25])
        with self.assertRaises(ValueError):
            bowl.crps(a,0,dict(price,support=[0,2]))
        with self.assertRaises(ValueError):
            bowl.crps(a,0,dict(price,support=[0,2],greater_first=[[2,2],[1.5,3]]))
