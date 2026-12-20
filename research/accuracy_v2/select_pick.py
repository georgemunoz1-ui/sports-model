"""Offline two-sided conditional selection audit. SELECT is a paper label only."""
from datetime import datetime
from dataclasses import dataclass, replace
from math import isfinite, log, log1p, exp, sqrt, fsum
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
            and -1 <= oos_brier_delta <= brier_d_ci_hi < 0)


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
    model_id: str = ""
    settlement_id: str = ""
    model_version: str = ""
    @property
    def approved(self):
        if not isinstance(self.model_version,str) or not self.model_version.strip():
            return False
        identity = {"league","market_type","model_id","settlement_id","model_version"}
        return is_approved(**{k:v for k,v in vars(self).items() if k not in identity})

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

def instant(value):
    if not isinstance(value, str):
        raise ValueError("Missing timestamp")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("Timestamp needs timezone")
    return stamp


def issue_clock(row):
    """The executable quote must be usable at the pregame decision."""
    captured, issued, expires, start = (
        instant(row[k]) for k in ("captured_at", "issued_at", "expires_at", "start_time_utc")
    )
    if not captured <= issued < min(expires, start):
        raise ValueError("Stale, future or in-play quote")
    return issued, start


def valid_line(market, line):
    if market == "ML":
        return line is None
    return (market in ("ATS", "TOTAL") and type(line) in (float, int)
            and isfinite(line) and (2*line) % 1 == 0 and (market != "TOTAL" or line > 0))


def _quote_gate(d, quote, model_id, settlement_id, line):
    from .diagnostics import compare
    try:
        if not isinstance(quote, dict):
            return "CONFLICT_UNRESOLVED"
        for key in ("event_id", "league", "market_type", "side", "fair_prob",
                    "best_offered_prob", "net_offered_prob"):
            if quote[key] != getattr(d, key):
                return "CONFLICT_UNRESOLVED"
        if (quote["model_id"] != model_id or quote["settlement_id"] != settlement_id
                or quote.get("line") != line or not valid_line(d.market_type, line)
                or not all(isinstance(v, str) and v.strip() for v in
                           (model_id, settlement_id, quote["source"], quote["snapshot_hash"]))):
            return "CONFLICT_UNRESOLVED"
        issue_clock(quote)
        if d.league != "NFL":
            return "OK"
        # This is the same snapshot's separate, away-oriented ML reference.
        # Neither an ATS probability nor an over probability is an ML anchor.
        if quote["source"] != "DraftKings":
            return "CONFLICT_UNRESOLVED"
        if d.market_type == "ML":
            away = d.model_prob if d.side == "away" else 1-d.model_prob
            fair = d.fair_prob if d.side == "away" else 1-d.fair_prob
            if (abs(away-quote["away_p"]) > 1e-12 or abs(fair-quote["dk_novig"]) > 1e-12):
                return "CONFLICT_UNRESOLVED"
        if d.market_type == "ATS" and quote["spread"] != (line if d.side == "away" else -line):
            return "CONFLICT_UNRESOLVED"
        return compare(quote["away_p"], quote["dk_novig"], quote["away_implied"],
                       quote["home_implied"], quote["spread"])
    except (KeyError, ValueError, TypeError, OverflowError):
        return "CONFLICT_UNRESOLVED"


def select_pick_lambda(event_id, status, league, market_type, side, model_prob, fair_prob,
                       best_offered_prob, bucket, min_edge_pp=1.5, *, net_offered_prob=None,
                       push=None, preferred=False, quote=None, model_id=None,
                       settlement_id=None, line=None, model_version=None):
    """Conditional on decided outcomes. Never authorize a wager."""
    d = SelectionDecision(event_id, league, market_type, side, 'NO_LEAN', 'invalid_inputs',
                          model_prob, fair_prob, best_offered_prob, push,
                          net_offered_prob=net_offered_prob)
    if status in ('LIVE', 'LIVE_HOLD', 'IN_PROGRESS'):
        return replace(d, disposition='LIVE_HOLD', reason='in_progress_pregame_kept_for_grading')
    if status == 'FINAL_IMMUTABLE':
        return replace(d, disposition='IMMUTABLE', reason='past_start')
    if status in ('FIT_QUARANTINE', 'CONFLICT_UNRESOLVED'):
        return replace(d, disposition='RESEARCH', reason=status)
    if status != 'FRESH':
        return replace(d, disposition='STALE_HOLD', reason='freshness_failed')
    if not all(isinstance(x, str) and x.strip() == x and x for x in
               (event_id, league, market_type, side)) or league != league.upper():
        return d
    sides = ("over", "under") if market_type == "TOTAL" else ("away", "home")
    if side not in sides or not valid_line(market_type, line):
        return d
    if not all(valid(p) for p in (model_prob, fair_prob, best_offered_prob)):
        return replace(d, reason='incomplete_probabilities')
    flag = _quote_gate(d, quote, model_id, settlement_id, line)
    if flag != "OK":
        return replace(d, disposition='RESEARCH', reason=flag)
    if preferred is not True:
        return replace(d, reason='not_model_preferred')
    if type(min_edge_pp) not in (int, float) or not isfinite(min_edge_pp) or min_edge_pp < 0:
        return d
    if not isinstance(bucket, LambdaBucket) or model_version != bucket.model_version or quote.get("model_version") != model_version or (
            bucket.league, bucket.market_type, bucket.model_id, bucket.settlement_id
    ) != (league, market_type, model_id, settlement_id):
        return replace(d, disposition='RESEARCH', reason='no_matching_bucket')
    if not bucket.approved:
        return replace(d, disposition='RESEARCH', reason='unapproved_bucket')
    if type(push) not in (int, float) or not 0 <= push < 1 or (
            line is not None and line % 1 and push != 0):
        return replace(d, disposition='RESEARCH', reason='push_rate_unknown')
    if not valid(net_offered_prob) or net_offered_prob < best_offered_prob:
        return replace(d, disposition='RESEARCH', reason='invalid_fee_adjusted_price')
    w = bucket.lam_hat
    pred = blend_logit(model_prob, fair_prob, w)
    edge = 100*(pred-net_offered_prob)
    roi = 100*(pred/net_offered_prob-1)
    eligible = edge + 1e-12 >= min_edge_pp and roi > 0
    return replace(d, disposition='SELECT' if eligible else 'NO_LEAN',
                   reason='paper_only' if eligible else 'offered_threshold',
                   blended_prob=pred, lam_used=w, edge_pp=edge,
                   edge_vs_fair_pp=100*(pred-fair_prob), roi_pct=roi)


def cluster_picks(decisions):
    # Accuracy first. EV never reverses a side.
    decisions=list(decisions)
    best={}
    for i,d in enumerate(decisions):
        if d.disposition!='SELECT':continue
        key=(d.league,d.event_id)
        rank=(d.model_prob*(1-d.push),-i)
        if key not in best or rank>best[key][0]:best[key]=(rank,i)
    return [replace(d,disposition='NO_LEAN',reason='game_cap') if d.disposition=='SELECT'
            and best[(d.league,d.event_id)][1]!=i else d for i,d in enumerate(decisions)]


def evaluate_sides(rows):
    """Retain all issued rows for grading, including holds and cap losers."""
    issued = list(rows)
    decisions = [select_pick_lambda(**r) for r in issued]
    # Quarantine is fixture-wide, including rows earlier in the input.
    flagged = {(d.league, d.event_id) for d in decisions if d.reason == "FIT_QUARANTINE"}
    for index, d in enumerate(decisions):
        if (d.league, d.event_id) in flagged and issued[index]["status"] == "FRESH":
            decisions[index] = replace(d, disposition="RESEARCH", reason="FIT_QUARANTINE")
    return cluster_picks(decisions), issued


def calibration_diagnostic(history, current):
    """Optional pregame native-score diagnostic, separate from decision authority."""
    from .postcal import prior_sample, venn_abers
    rows = prior_sample(history, current)
    result = dict(status="RESEARCH", action=False, official_units=0, n_games=len(rows))
    if len({y for _, y in rows}) < 2:
        return dict(result, reason="MISSING_CLASS", p0=None, p1=None, width=None)
    scores, labels = zip(*rows)
    p0, p1 = venn_abers(scores, labels, current["model_prob"])
    return dict(result, reason="VENN_ABERS_DIAGNOSTIC", p0=p0, p1=p1, width=p1-p0)
