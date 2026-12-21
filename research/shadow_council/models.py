"""Two market-blind, league-local score models. Only team IDs, scores and venue enter."""
from collections import defaultdict
from math import exp, sqrt

import numpy as np

FORM = 'form.attack_defense.v1'
ANALOG = 'elo.tempo_analogs.v1'
TRACKS = ('CBB','FBS','FCS','NFL','NBA','WNBA','NHL','MLB','MLS')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def distribution(home, away, weights, league):
    mass = defaultdict(float)
    for h, a, w in zip(home, away, weights, strict=True):
        if h != a or league in ('NFL','MLS'):
            mass[(int(h),int(a))] += float(w)
    total = sum(mass.values())
    require(total > 0 and np.isfinite(total), 'empty score law')
    return [[h,a,v/total] for (h,a),v in sorted(mass.items()) if v > 0]


def form(rows, home, away, neutral, league):
    """Recency-weighted offense and opposing defense, shrunk toward league scoring."""
    scores = defaultdict(list)
    pool = []
    for h,a,x,y,n,_ in rows:
        scores[h].append((x,y))
        scores[a].append((y,x))
        pool.extend((x,y))
    support = sorted(set(pool))
    idx = {x:i for i,x in enumerate(support)}
    prior = np.bincount([idx[x] for x in pool])/len(pool)

    def strength(t, component):
        games = scores[t]
        result = np.zeros_like(prior)
        for length in (5,10,15):
            recent = games[-length:]
            counts = np.bincount([idx[r[component]] for r in recent], minlength=len(prior))
            result += (counts+5*prior)/(len(recent)+5)/3
        return result

    def offense(team, opp, side):
        base = .5*(strength(team,0)+strength(opp,1))
        if neutral:
            return base
        venue = [idx[r[side]] for r in rows if not r[4]]
        level = (np.bincount(venue,minlength=len(prior))+50*prior)/(len(venue)+50)
        p = base*np.sqrt(level/prior)
        return p/p.sum()

    prob = np.outer(offense(home,away,2),offense(away,home,3))
    return distribution(np.repeat(support,len(support)),np.tile(support,len(support)),
                        prob.ravel(),league)


def analog(rows, home, away, neutral, league):
    """Predict from entire historical score pairs at comparable *pregame* strengths."""
    rating = defaultdict(float)
    totals = defaultdict(list)

    def features(h,a,n):
        pace = [np.mean(totals[t][-10:]) if totals[t] else np.nan for t in (h,a)]
        return (rating[h]-rating[a],sum(pace)/2, float(n))

    features_before, pairs = [], []
    for h,a,x,y,n,_ in rows:
        sample = features(h,a,n)
        if np.isfinite(sample[1]):
            features_before.append(sample)
            pairs.append((x,y))
        delta = .28*((1 if x>y else .5 if x==y else 0) - 1/(1+exp(-sample[0])))
        rating[h] += delta
        rating[a] -= delta
        totals[h].append(x+y)
        totals[a].append(x+y)
    require(len(pairs)>=12, 'insufficient analogs')
    raw = np.asarray(features_before)
    scale = np.maximum(raw.std(axis=0),[.25,1.,1.])
    distances = ((raw-features(home,away,neutral))/scale)**2
    weights = np.exp(-.5*distances.sum(axis=1))+.025
    x,y = zip(*pairs)
    return distribution(x,y,weights,league)


def challengers(history, home, away, neutral, league, issues=None):
    require(league in TRACKS and home!=away and type(neutral) is bool, 'identity')
    rows = [row for _,row in sorted(history.items(),key=lambda kv:(kv[1][5],kv[0]))
            if row[2]!=row[3] or league in ('NFL','MLS')]
    require(len(rows)>=24, 'short season history')
    for team in (home,away):
        require(sum(team in r[:2] for r in rows)>=3, 'insufficient team history')
    results={}
    for name,method in ((FORM,form),(ANALOG,analog)):
        try:
            results[name]=method(rows,home,away,neutral,league)
        except (ValueError,ArithmeticError) as exc:
            if issues is None:
                raise
            issues.append(name+' held: '+str(exc))
    return results


def settle(law, market, line, league):
    require(market in ('ML','ATS','OU'), 'unknown market')
    require((line is None if market=='ML' else type(line) in (int,float)
             and np.isfinite(line) and line*2==round(line*2)), 'unsupported contract')
    h,a,p = np.asarray(law,dtype=float).T
    require(np.all(p>=0) and abs(p.sum()-1)<1e-8, 'invalid probability')
    value = h+a-line if market=='OU' else h-a+(line or 0)
    probs = [float(p[value>0].sum()),float(p[value<0].sum())]
    push = float(p[value==0].sum())
    if league=='MLS' and market=='ML':
        return dict(p=probs+[push], push=0.)
    require(sum(probs)>0,'no decisive mass')
    return dict(p=[x/sum(probs) for x in probs],push=push)
