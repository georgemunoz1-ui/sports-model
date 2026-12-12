"""Only generated examples. Never use test identities for research enrollment."""
import unittest,copy,os
from datetime import timedelta
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature
from admission import *
from direction02 import evaluate,walk,earlier,stable_beta,loss
import numpy as np
import pandas as pd

class Check(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.getenv('RUNNER_ENVIRONMENT')!='github-hosted':raise RuntimeError('hosted test only')
        cls.secret={r:Ed25519PrivateKey.generate() for r in ('source','witness','ledger')}
        cls.keys={k:v.public_key().public_bytes_raw().hex() for k,v in cls.secret.items()}
    def packet(self,i=0,change=None):
        d=datetime(2017+i//240,1+(i%240)//80,1+(i%80)//4,20,tzinfo=timezone.utc)
        clock=lambda h:(d+timedelta(hours=h)).isoformat()
        common=dict(event=str(i),home='H',away='A',tip=clock(0))
        raw=wire({'test':i})
        q=dict(**common,home_line=-2.5,away_line=2.5,home_price=-110,away_price=-105,
            book='DraftKings',kind='OPENING',league='CBB',market='FULL_GAME_SPREAD_INCLUDING_OT',
            source_event=str(i),source_quote='q'+str(i),provider='fixture',published_utc=clock(-8),
            raw_sha256=hashlib.sha256(raw).hexdigest())
        m=dict(**common,cutoff_utc=clock(-3),issued_utc=clock(-2),market_blind=True,model_A='frozen_A',
            model_R='nested_R',margin_A=6 if i%2 else 1,margin_R=5 if i%3 else -2)
        f=dict(**common,status='FINAL',available_utc=clock(4),home_score=85 if i%3 else 70,away_score=80)
        c=dict(captured_utc=clock(-6),witnessed_utc=clock(-1))
        if change:change(q,c,m,f)
        c.update(quote_sha256=digest(q),forecast_sha256=digest(m))
        def sign(role,obj,key):
            return dict(data=obj,signature=self.secret[key].sign(wire([role,obj])).hex())
        return dict(publication=sign('source',q,'source'),receipt=sign('witness',c,'witness'),
            forecast=sign('forecast',m,'ledger'),result=sign('result',f,'ledger'),raw_hex=raw.hex())
    def test_signed_pair(self):
        self.assertEqual(qualified(self.packet(),self.keys)['line'],-2.5)
    def test_bad_signatures_and_bytes(self):
        p=self.packet();p['publication']['data']['published_utc']='2016-01-01T00:00:00Z'
        with self.assertRaises(InvalidSignature):qualified(p,self.keys)
        p=self.packet();p['raw_hex']='0f'
        with self.assertRaises(ValueError):qualified(p,self.keys)
        with self.assertRaises(ValueError):qualified(self.packet(),{})
        with self.assertRaises(ValueError):qualified(self.packet(),dict(self.keys,witness=self.keys['source']))
    def test_bad_clock_and_contract(self):
        for change in [lambda q,c,m,f:q.update(published_utc=m['cutoff_utc']),
            lambda q,c,m,f:q.update(published_utc='2017-01-01T00:00:00'),
            lambda q,c,m,f:q.pop('published_utc'),
            lambda q,c,m,f:c.update(captured_utc=m['cutoff_utc']),
            lambda q,c,m,f:c.update(captured_utc=f['available_utc']),
            lambda q,c,m,f:q.update(kind='CLOSING'),lambda q,c,m,f:q.update(away_line=-2.5),
            lambda q,c,m,f:m.update(home='wrong'),lambda q,c,m,f:f.update(status='LIVE'),
            lambda q,c,m,f:m.update(market_blind=False),lambda q,c,m,f:q.update(home_price=-1)]:
            with self.assertRaises((ValueError,KeyError)):qualified(self.packet(change=change),self.keys)
    def test_census_and_empty(self):
        with self.assertRaises(ValueError):admit([self.packet()]*2,self.keys,['0','0'])
        with self.assertRaises(ValueError):admit([],self.keys,['0'])
        r,folds,e=evaluate([],{},[])
        self.assertIsNone(r['scores']);self.assertFalse(folds);self.assertTrue(e.empty)
    def test_scores_and_season_balance(self):
        self.assertAlmostEqual(loss(.5,0)[0],.5)
        b=stable_beta(np.array([1.,1.]),np.array([1,0]),np.array([1,2]))
        v=stable_beta(np.array([1.,1.,1.]),np.array([1,1,0]),np.array([1,1,2]))
        self.assertAlmostEqual(b,v)
        self.assertEqual(stable_beta(np.array([5.]),np.array([0]),np.array([1])),0.)
    def test_multi_season_chronology(self):
        packets=[self.packet(i) for i in range(720)]
        ids=list(map(str,range(720)))
        result,folds,e=evaluate(packets,self.keys,ids)
        self.assertEqual(len(e),560);self.assertEqual(e.season.nunique(),3)
        self.assertTrue(all(f['latest_admitted']<f['cut'] for f in folds if f['status']=='EVALUATED'))
        self.assertTrue(e.qualification.eq('NO_PICK').all() and e.units.eq(0).all())
        self.assertTrue(result['retention']['minimum_met'])
        self.assertEqual(result['scores'][0]['n'],len(e))
        self.assertTrue(np.all(np.sign(e.stable-.5)==np.sign(np.where(e['switch'],e.r,e.a)+e.line)))
        rows=admit(packets,self.keys,ids)
        v=pd.DataFrame(rows)
        self.assertTrue(earlier(v.assign(available=v.cut.max()+999999),v.tail(4)).empty)
        for r in rows:
            if r['season']==2019:r['y']=1-r['y']
        other,_=walk(rows)
        self.assertTrue(e[e.day<'2019-02-01'].stable.equals(other[other.day<'2019-02-01'].stable))
if __name__=='__main__':unittest.main()
