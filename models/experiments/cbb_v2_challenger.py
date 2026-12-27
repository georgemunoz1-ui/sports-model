"""Separate unqualified point-margin challengers. No live/default registration."""
from datetime import datetime, timedelta
import math
from statistics import mean

ROLLING_ID = "cbb.men.d1.opponent_adjusted_score_residual.v2.rolling15.h6.margin.research"
MATCHUP_ID = "cbb.men.d1.opponent_adjusted_score_residual.v2.interaction005.margin.research"
COMBINED_ID = "cbb.men.d1.opponent_adjusted_score_residual.v2.rolling15.interaction005.margin.research"
WINDOW = 15
HALF_LIFE_GAMES = 6
GAMMA = 0.05  # inverse points-per-100-possessions units for the literal user formula
LAG = timedelta(hours=48)

def clock(s):
    t = s if isinstance(s, datetime) else datetime.fromisoformat(s.replace("Z","+00:00"))
    if t.utcoffset() is None:
        raise ValueError("OFFSET_REQUIRED")
    return t

def finite(x):
    v = float(x)
    if not math.isfinite(v): raise ValueError("NONFINITE")
    return v

def rolling_bias(prior_residuals, *, cutoff):
    """Newest 15 eligible historical forecast-minus-actual residuals.
    A result availability time is mandatory. Historical reconstruction must
    label any supplied availability proxy; it is not authenticated live input.
    """
    cutoff = clock(cutoff)
    seen = set()
    eligible = []
    for r in prior_residuals:
        eid = r["event_id"]
        if not eid or eid in seen: raise ValueError("RESIDUAL_IDENTITY")
        seen.add(eid)
        start, available = clock(r["start"]), clock(r["available"])
        if available < start: raise ValueError("INVALID_RESULT_CLOCK")
        if available >= cutoff: continue
        eligible.append((start,eid,finite(r["residual"])))
    eligible.sort(key=lambda v: (v[0],v[1]), reverse=True)
    chosen=eligible[:WINDOW]
    if len(chosen)!=WINDOW: raise ValueError("INSUFFICIENT_15_RESIDUAL_HISTORY")
    w=[2.0**(-i/HALF_LIFE_GAMES) for i in range(WINDOW)]
    w=[v/sum(w) for v in w]
    return {"bias":sum(a[2]*b for a,b in zip(chosen,w)),
            "source_event_ids":[a[1] for a in chosen],"weights":w}

def matchup_rate(league_rate, offense, defense, *, gamma=GAMMA):
    # O = team's scoring rate minus league rate; D = league rate minus
    # opponent allowed rate (positive = stronger defense). Literal supplied
    # +gamma*O*D is NOT a universal 5% amplification or weak-defense boost.
    l,o,d,g=map(finite,(league_rate,offense,defense,gamma))
    return l+o-d+g*o*d

def interaction_margin(league_rate, home_for, home_against, away_for, away_against, possessions):
    l,hf,ha,af,aa,p=map(finite,(league_rate,home_for,home_against,away_for,away_against,possessions))
    if min(l,hf,ha,af,aa,p)<=0: raise ValueError("RATE_OR_POSSESSION_DOMAIN")
    oh,oa=hf-l,af-l
    dh,da=l-ha,l-aa
    home=matchup_rate(l,oh,da)
    away=matchup_rate(l,oa,dh)
    home_add=matchup_rate(l,oh,da,gamma=0)
    away_add=matchup_rate(l,oa,dh,gamma=0)
    if min(home,away)<=0: raise ValueError("INTERACTION_RATE_OUT_OF_DOMAIN")
    # Apply only the interaction increment to incumbent; don't add another
    # independent offense/defense baseline or home advantage.
    shift=((home-home_add)-(away-away_add))*p/100
    return {"shift":shift,"home_rate":home,"away_rate":away,"home_offense":oh,
            "away_offense":oa,"home_defensive_strength":dh,"away_defensive_strength":da,
            "league_rate":l,"possessions":p,"gamma":GAMMA}
