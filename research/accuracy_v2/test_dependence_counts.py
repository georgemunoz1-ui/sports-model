"""Synthetic controls only. No prospective evidence or native forecasts."""
import unittest
import numpy as np
from . import counts, dependence


def fixture():
    return [dict(event_id=str(i),date='2024-02-01',resolved_on='2024-02-02',
                 period='REGULATION',league='synthetic',home_score=h,away_score=a)
            for i,(h,a) in enumerate([(0,0),(1,1),(0,1),(0,0),(3,2),(1,0),
                                       (0,0),(0,1),(2,0),(2,2),(2,3),(4,4)])]


SCOPE = dict(cutoff='2024-02-03',period='REGULATION')
TERMS = dict(period='REGULATION',score_period='REGULATION',tie_policy='REFUND',
             home_spread=-1,total=3)


class Tests(unittest.TestCase):
    def test_scope(self):
        for change in [dict(resolved_on=SCOPE['cutoff']),dict(period='FULL_GAME'),
                       dict(home_score=-1),dict(event_id='1'),dict(league='other')]:
            rows=fixture()
            rows[0].update(change)
            for fit in (counts.fit, dependence.fit):
                self.assertRaises(ValueError,fit,rows,**SCOPE)

    def test_dependence(self):
        model=dependence.fit(fixture(),**SCOPE)
        self.assertEqual(model,dependence.fit(reversed(fixture()),**SCOPE))
        out=[]
        for family in ('gaussian','student_t'):
            kwargs=dict(seed=42,n=1200,family=family)
            samples=dependence.draw(model,**kwargs)
            np.testing.assert_array_equal(samples,dependence.draw(model,**kwargs))
            np.testing.assert_array_equal(np.sort(samples,axis=0).T,
                                          np.repeat(model['marginals'],100,axis=1))
            out.append(samples)
        self.assertFalse(np.array_equal(*out))
        self.assertRaises(ValueError,dependence.draw,model,family='student_t',n=10,df=2,seed=42)

    def test_laws(self):
        model=counts.fit(fixture(),**SCOPE)
        self.assertGreater(model['gamma_variance'],0)
        for name in ('dixon_coles','bivariate_poisson','shared_gamma_nb'):
            p=counts.law(model,family=name,max_score=80)
            self.assertAlmostEqual(float(p.sum()),1.)
            self.assertAlmostEqual(float(p.sum(axis=1)@np.arange(81)),model['home_rate'])
            self.assertAlmostEqual(float(p.sum(axis=0)@np.arange(81)),model['away_rate'])
            self.assertRaises(ValueError,counts.law,model,family=name,max_score=1)
            if name=='bivariate_poisson':
                for m in range(-4,5):
                    self.assertAlmostEqual(float(np.trace(p,offset=-m)),counts.skellam_margin(model,m))
            if name=='dixon_coles':
                independent=counts.law(dict(model,dc_rho=0.),family=name,max_score=80)
                np.testing.assert_allclose(p.sum(axis=0),independent.sum(axis=0))
                np.testing.assert_allclose(p.sum(axis=1),independent.sum(axis=1))
                np.testing.assert_array_equal(p[2:,:],independent[2:,:])

    def test_contracts(self):
        p=np.array([[.1,.1,.1],[.1,.1,.1],[.2,.1,.1]])
        r=counts.settle(p,**TERMS)
        self.assertAlmostEqual(r['moneyline']['HOME']['push'],.3)
        self.assertAlmostEqual(r['margin']['HOME']['push'],.2)
        self.assertAlmostEqual(r['total']['OVER']['push'],.2)
        d=counts.settle(p,**dict(TERMS,tie_policy='DRAW',total=2.5))
        self.assertAlmostEqual(d['moneyline']['DRAW']['win'],.3)
        self.assertEqual(d['total']['OVER']['push'],0)
        for k in ('HOME','AWAY','DRAW'):
            self.assertEqual(d['moneyline'][k]['push'],0)
        self.assertRaises(ValueError,counts.settle,p,**dict(TERMS,period='FULL_GAME'))
        self.assertRaises(ValueError,counts.settle,p,**dict(TERMS,total=2.25))
        self.assertRaises(ValueError,counts.settle,p*.9,**TERMS)
