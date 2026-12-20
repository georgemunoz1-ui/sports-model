"""Offline two-sided conditional selection audit. SELECT is a paper label only."""
from collections import defaultdict
from dataclasses import dataclass, replace
from math import isfinite, log, log1p, exp, sqrt, fsum
from random import Random
from statistics import mean
from typing import Optional, Literal

MIN_PICKS, MIN_GAMES = 200, 100

def valid(p):
    return type(p) in (float,int) and isfinite(p) and 0<p<1

def _odds(odds):
    if len(odds) not in (2,3) or not all(type(x) in (int,float) and isfinite(x) and x>1 for x in odds):
        raise ValueError('Invalid decimal odds')
    return [1/x for x in odds]

def _root(f,lo,hi):
    if not f(lo)<=0<=f(hi):raise ValueError('Unbracketed root')
    for _ in range(58):
        mid=(lo+hi)/2
        if f(mid)<0:lo=mid
        else:hi=mid
    return (lo+hi)/2

def devig_power(decimal_odds):
    raw=_odds(decimal_odds)
    hi=1
    while fsum(q**hi for q in raw)>1:hi*=2
    k=_root(lambda x:1-fsum(q**x for q in raw),0,hi)
    return [q**k for q in raw]

def devig_shin(decimal_odds):
    raw=_odds(decimal_odds);s=fsum(raw)
    if abs(s-1)<1e-13:return raw
    if s<1:raise ValueError('Shin requires a nonnegative overround')
    def probs(z):
        return [2*q*q/s/(sqrt(z*z+4*(1-z)*q*q/s)+z) for q in raw]
    return probs(_root(lambda z:1-fsum(probs(z)),0,1))

def logit(p):
    if not valid(p):raise ValueError('Probability must be strictly between zero and one')
    return log(p)-log1p(-p)

def sigmoid(x):
    return 1/(1+exp(-x)) if x>=0 else exp(x)/(1+exp(x))

def blend_logit(model_prob,market_prob,lam):
    if not isfinite(lam):raise ValueError('Weight')
    return sigmoid(logit(market_prob)+lam*(logit(model_prob)-logit(market_prob)))

def fit(points):
    if not points or not any(abs(z[1])>1e-12 for z in points):return None
    lo,hi=-1.,2.
    for _ in range(34):
        mid=(lo+hi)/2
        if fsum(d*(sigmoid(a+mid*d)-y) for a,d,y in points)>0:hi=mid
        else:lo=mid
    return (lo+hi)/2

def bh(values,alpha=.05):
    k=sorted(values,key=values.get)
    if any(not (0<=v<=1) for v in values.values()):raise ValueError('p-value')
    n=max([j for j,key in enumerate(k,1) if values[key]<=alpha*j/len(k)]+[0])
    return {key:i<n for i,key in enumerate(k)}

def is_approved(*,n_picks,n_games,bh_pass,lam_hat,lam_fold_ci_lo,
                oos_brier_delta,brier_d_ci_hi,min_picks=200,min_games=100):
    return (all(type(x) is int and x>=0 for x in (n_picks,n_games,min_picks,min_games))
            and all(type(x) in (int,float) and isfinite(x)
                    for x in (lam_hat,lam_fold_ci_lo,oos_brier_delta,brier_d_ci_hi))
            and n_picks>=max(200,min_picks) and max(100,min_games)<=n_games<=n_picks
            and bh_pass is True and 0<lam_fold_ci_lo<=lam_hat<=1
            and oos_brier_delta<0 and brier_d_ci_hi<0)


@dataclass(frozen=True)
class LambdaBucket:
    league:str
    market_type:str
    n_picks:int
    n_games:int
    lam_hat:Optional[float]
    lam_fold_ci_lo:Optional[float]
    brier_d_ci_hi:Optional[float]
    bh_pass:bool
    oos_brier_delta:Optional[float]
    min_picks:int=MIN_PICKS
    min_games:int=MIN_GAMES
    @property
    def approved(self):
        return is_approved(**{k:v for k,v in vars(self).items() if k not in ('league','market_type')})

@dataclass(frozen=True)
class SelectionDecision:
    event_id:str
    league:str
    market_type:str
    side:str
    disposition:Literal["LIVE_HOLD","STALE_HOLD","IMMUTABLE","RESEARCH","SELECT","NO_LEAN"]
    reason:str
    model_prob:float
    fair_prob:Optional[float]
    best_offered_prob:Optional[float]
    push:Optional[float]
    blended_prob:Optional[float]=None
    lam_used:float=0.
    edge_pp:Optional[float]=None
    edge_vs_fair_pp:Optional[float]=None
    roi_pct:Optional[float]=None
    net_offered_prob:Optional[float]=None
    action:bool=False
    official_units:float=0.

def select_pick_lambda(event_id,status,league,market_type,side,model_prob,fair_prob,best_offered_prob,bucket,
                       min_edge_pp=1.5,*,net_offered_prob, push=0.,preferred=True):
    # Conditional win probabilities on decided outcomes. push is unconditional.
    d=SelectionDecision(event_id,league,market_type,side,'NO_LEAN','invalid_inputs',model_prob,fair_prob,best_offered_prob,push)
    if status in ('LIVE','LIVE_HOLD','IN_PROGRESS'):
        return replace(d,disposition='LIVE_HOLD',reason='in_progress_pregame_kept_for_grading')
    if status=='FINAL_IMMUTABLE':return replace(d,disposition='IMMUTABLE',reason='past_start')
    if status!='FRESH':return replace(d,disposition='STALE_HOLD',reason='freshness_failed')
    if preferred is not True:return replace(d,reason='not_model_preferred')
    if not all(valid(p) for p in (model_prob,fair_prob,best_offered_prob)):return replace(d,reason='incomplete_probabilities')
    if not side or not event_id or type(min_edge_pp) not in (int,float) or not isfinite(min_edge_pp) or min_edge_pp<0:return d
    if bucket is None or (bucket.league,bucket.market_type)!=(league,market_type):
        return replace(d,disposition='RESEARCH',reason='no_matching_bucket')
    if not bucket.approved:
        return replace(d,disposition='RESEARCH',reason=f'unapproved picks={bucket.n_picks} games={bucket.n_games} lambda={bucket.lam_hat} lower={bucket.lam_fold_ci_lo} BH={bucket.bh_pass} delta={bucket.oos_brier_delta}')
    if type(push) not in (int,float) or not 0<=push<1:return replace(d,disposition='RESEARCH',reason='push_rate_unknown')
    w=min(1.,bucket.lam_hat)
    pred=blend_logit(model_prob,fair_prob,w)
    if not valid(net_offered_prob) or net_offered_prob<best_offered_prob:
        return replace(d,disposition='RESEARCH',reason='invalid_fee_adjusted_price')
    edge=100*(pred-net_offered_prob)
    roi=100*(pred/net_offered_prob-1)
    eligible=edge+1e-12>=min_edge_pp and roi>0
    return replace(d,disposition='SELECT' if eligible else 'NO_LEAN',reason='paper_only' if eligible else 'offered_threshold',
                   blended_prob=pred,lam_used=w,edge_pp=edge,edge_vs_fair_pp=100*(pred-fair_prob),roi_pct=roi,net_offered_prob=net_offered_prob)

def cluster_picks(decisions):
    # Accuracy first. EV never reverses a side.
    decisions=list(decisions)
    best={}
    for i,d in enumerate(decisions):
        if d.disposition!='SELECT':continue
        key=(d.league,d.event_id)
        rank=(d.blended_prob*(1-d.push),d.roi_pct,-i)
        if key not in best or rank>best[key][0]:best[key]=(rank,i)
    return [replace(d,disposition='NO_LEAN',reason='game_cap') if d.disposition=='SELECT'
            and best[(d.league,d.event_id)][1]!=i else d for i,d in enumerate(decisions)]


def evaluate_sides(rows):
    """Retain all issued rows for grading, including holds and cap losers."""
    from .diagnostics import compare
    issued = list(rows)
    decisions = []
    for row in issued:
        args = dict(row)
        quote = args.pop('quote', None)
        if args['status']=='FRESH' and args['league']=='NFL':
            flag = compare(**quote) if quote else 'CONFLICT_UNRESOLVED'
            if flag!='OK':
                args['status']=flag
        decision = select_pick_lambda(**args)
        if args['status'] in ('FIT_QUARANTINE','CONFLICT_UNRESOLVED'):
            decision = replace(decision,disposition='RESEARCH',reason=args['status'])
        decisions.append(decision)
    return cluster_picks(decisions), issued
