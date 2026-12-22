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

    def test_prior_year_at_event_level(self):
        from .independent import previous_score
        event=dict(id='8',season=dict(year=2025,type=2),date='2025-10-01T00:00Z',
            status=dict(type=dict(name='STATUS_FINAL',completed=True)),
            competitions=[dict(neutralSite=False,competitors=[
                dict(homeAway='home',team=dict(id='1'),score='20'),
                dict(homeAway='away',team=dict(id='2'),score='16')])])
        src=dict(league='NFL',captured='2026-12-21T16:00Z')
        self.assertEqual(previous_score(event,src,2025,{'1'},set())[:4],('1','2',20,16))
        self.assertIsNone(previous_score(event,src,2026,{'1'},set()))
        self.assertIsNone(previous_score(event,src,2025,{'1'},{'8'}))

    def test_three_way_and_stage_markets(self):
        from .freeze import soccer_quote, compare
        from models.common.discrete_research import make_distribution
        g=dict(quote={},captured='2026-12-21T16:00Z')
        prices={s:dict(close=dict(odds='+200')) for s in ('home','away','draw')}
        e=dict(competitions=[dict(odds=[dict(provider=dict(name='Test'),moneyline=prices)])])
        self.assertEqual(soccer_quote(g,e)['draw_ml'],200)
        del prices['draw']
        self.assertFalse(soccer_quote(g,e))
        law=make_distribution([-4,2,5],[.3,.1,.6],league='nba',product='margin',
                              settlement='FULL_GAME_OT',model_id='native',provenance={})
        r=dict(league='NBA',laws={},stage_control=dict(ML=[.6,.4],ATS=law))
        cells=compare(r,dict(home_line=-2,total=220))
        self.assertAlmostEqual(cells['ATS']['arms']['incumbent']['p'][0],2/3)
        self.assertFalse(cells['OU']['arms'])
        self.assertEqual(cells['ML']['arms']['incumbent']['p'],[.6,.4])

    def test_schedule_merge_and_independent_failures(self):
        from unittest.mock import patch
        from . import independent
        from .models import challengers
        sample=('1','2',100,98,False,'2026-10-01T20:00Z')
        with patch.object(independent,'collect',return_value=({'99':sample},{})), \
             patch.object(independent,'previous',return_value=({},{})):
            independent.inputs(Path('.'),'FBS',[dict(hid='1',aid='2')],{'99':sample},set(),dict(season=2026),set())
        rows={str(i):('1' if i<12 else '2',str(i+3),20,14,False,'2026-11-01T00:00Z') for i in range(24)}
        notes=[]
        self.assertEqual(list(challengers(rows,'1','2',False,'FBS',notes)),[FORM])
        self.assertIn('insufficient analogs',notes[0])

    def test_archive_priority(self):
        from . import rollover
        import json
        from unittest.mock import patch
        a=dict(id=1,created_at='2026-12-22T12:00Z',name='council-shadow-2026-12-22-11-1',digest='hash',
               workflow_run=dict(id=11,head_branch='main',repository_id=1,head_repository_id=1,head_sha='abcdef'))
        newer=dict(a,id=2,created_at='2026-12-22T15:00Z')
        pr=dict(a,id=3,created_at='2026-12-22T09:00Z',workflow_run=dict(a['workflow_run'],head_branch='test'))
        def answer(path):
            if path.startswith('runs/'):
                return json.dumps(dict(path='.github/workflows/council-lab.yml',event='workflow_run',
                                       run_attempt=1,head_sha='abcdef'))
            return json.dumps(dict(artifacts=[pr,newer,a]))
        with patch.object(rollover,'api',side_effect=answer):
            self.assertEqual(rollover.primary('2026-12-22')['artifact'],1)
            self.assertIsNone(rollover.primary('2026-12-20'))

    def test_retained_winner_and_rejected_orientation(self):
        from .native import retained, bind
        import io,json
        import numpy as np
        from hashlib import sha256
        row=dict(event_id='NBA:123',home_team='BOS',away_team='UTA',model_winner='BOS',sim_p=.6,
                 forecast_status='FORECAST_GENERATED',start_time_utc='2026-12-22T00:00Z',
                 input_snapshot_hash='evidence',model_state_config_hash='state',action_authority=False,dose=0,
                 simulation=dict(draw_directory='draws/NBA_123'))
        receipt=dict(card='card/card.json',verified_event_ids=['NBA:123'])
        card=dict(league='NBA',forecasts=[row],generated_at_utc='2026-12-21T12:00Z',simulation_count=100000,
                  card_date='2026-12-21',authority='SHADOW_ONLY',actionable=False,
                  pit_provenance=dict(source_attestation=dict(status='RAW_BYTES_AND_RECEIPTS_VERIFIED')))
        g=dict(league='NBA',id='123',home='Boston',away='Utah',habbr='BOS',aabbr='UTA',start=row['start_time_utc'])
        self.assertEqual(bind(g,receipt,card,card['card_date']),row)
        with self.assertRaises(ValueError):
            bind(dict(g,habbr='UTA'),receipt,card,card['card_date'])
        buf=io.BytesIO()
        np.save(buf,np.arange(100000)<60000)
        def read(name,expected=None):
            data=buf.getvalue()
            if name.endswith('manifest.json'):
                return json.dumps({'winner_draws.npy':sha256(data).hexdigest()})
            self.assertEqual(expected,sha256(data).hexdigest())
            return data
        self.assertEqual(retained(row,receipt,card,read),[.6,.4])
