"""Research-only empirical marginal copulas, with no production routing.

Both candidates use the same training-only Kendall tau-b and the same
sorted marginal samples. A Student t pair has one shared chi-square scale
per draw. Rank reordering preserves each original score histogram exactly
when n is a multiple of the sample size, otherwise to within one draw per
CDF boundary. Partial identification from discrete ties remains a limitation.
"""
from datetime import date
from hashlib import sha256
import json
import math

import numpy as np
from scipy.stats import kendalltau


PERIODS = {'REGULATION', 'FULL_GAME', 'FULL_GAME_OT_REGULAR', 'REGULATION_90_STOPPAGE'}


def _date(value):
    d = date.fromisoformat(value)
    if d.isoformat() != value:
        raise ValueError('canonical ISO date required')
    return d


def training(rows, *, cutoff, period):
    """Reject, rather than silently filter, late, duplicate or mixed observations."""
    if period not in PERIODS:
        raise ValueError('unsupported period')
    boundary = _date(cutoff)
    seen, records, leagues = set(), [], set()
    for r in rows:
        eid = r['event_id']
        if not isinstance(eid, str) or not eid.strip() or eid != eid.strip() or eid in seen:
            raise ValueError('duplicate or missing event identity')
        seen.add(eid)
        leagues.add(r.get('league'))
        if r['period'] != period or not _date(r['date']) <= _date(r['resolved_on']) < boundary:
            raise ValueError('period or train/test boundary violation')
        scores = r['home_score'], r['away_score']
        if any(type(v) not in (float,int) or not 0 <= v <= 10000 or v != int(v) for v in scores):
            raise ValueError('invalid paired scores')
        records.append((eid,r['date'],r['resolved_on'],*map(int,scores)))
    if len(records) < 2 or len(leagues) != 1:
        raise ValueError('insufficient or mixed cohort')
    records.sort()
    league = leagues.pop()
    if not isinstance(league, str) or not league.strip():
        raise ValueError("missing league")
    payload = json.dumps([league,period,cutoff,records], separators=(',',':')).encode()
    meta = dict(period=period, cutoff=cutoff, league=league, train_n=len(records),
                training_sha256=sha256(payload).hexdigest(), action_authority=False,
                predictive_validation='HOLD')
    return meta, np.array([r[-2:] for r in records],dtype=np.int64)


def fit(rows, *, cutoff, period):
    meta, scores = training(rows, cutoff=cutoff, period=period)
    tau = float(kendalltau(*scores.T, variant='b').statistic)
    if not math.isfinite(tau):
        raise ValueError('dependence unidentified for constant margin')
    return dict(meta, schema='empirical_copula.v1.shadow', kendall_tau_b=tau,
                rho=math.sin(math.pi*tau/2), marginals=np.sort(scores,axis=0).T.tolist())


def draw(model, *, family, seed, n, df=5):
    """Return paired empirical scores in [home, away] order using explicit PCG64."""
    if model['schema'] != 'empirical_copula.v1.shadow' or family not in ('gaussian','student_t'):
        raise ValueError('unknown dependence model')
    if type(n) is not int or not 0 < n <= 2_000_000 or type(seed) is not int or seed < 0:
        raise ValueError('positive count and nonnegative integer seed required')
    if family == 'student_t' and (type(df) not in (int,float) or not 2 < df <= 1000):
        raise ValueError('finite variance t degrees of freedom required')
    rho = model['rho']
    marginals = np.asarray(model['marginals'])
    m = model['train_n']
    if (not -1 <= rho <= 1 or m < 2 or marginals.shape != (2,m)
            or marginals.dtype.kind not in 'iu' or marginals.min() < 0
            or np.any(marginals[:,1:] < marginals[:,:-1])):
        raise ValueError('invalid copula parameters')
    rng = np.random.Generator(np.random.PCG64(seed))
    z = rng.standard_normal((n,2))
    z[:,1] = rho*z[:,0] + math.sqrt(max(0.,1-rho*rho))*z[:,1]
    if family == 'student_t':
        z /= np.sqrt(rng.chisquare(df, size=(n,1))/df)
    indices = ((2*np.arange(n,dtype=np.int64)+1)*m)//(2*n)
    pairs = np.empty((n,2),dtype=np.int64)
    for j in (0,1):
        pairs[np.argsort(z[:,j],kind='stable'),j] = marginals[j,indices]
    return pairs
