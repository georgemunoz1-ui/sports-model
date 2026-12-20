"""Research only. Learn symmetric margin bias within one model and league.
Trusted archive inputs required. No market, live or registration interface.
"""
import math
from datetime import datetime
from statistics import fmean

def clock(value):
    t=datetime.fromisoformat(value.replace('Z','+00:00'))
    if t.utcoffset() is None:
        raise ValueError('missing timezone')
    return t

def correct(history, *, league, model, event, cutoff, start, margin):
    """Return an additive adjustment or an explicit hold. Never edit original draws.
    20-point split is fixed before evaluation. Shrink residuals toward zero
    with 50 effective observations. Both choices need forward validation.
    """
    end=clock(cutoff)
    if not all((league,model,event)) or end>=clock(start) or not math.isfinite(margin):
        raise ValueError('target')
    if margin==0: return {'state':'HOLD_TIED_MEAN'}
    errors=[]
    seen=set()
    for row in history:
        if (row['league'],row['model'])!=(league,model):continue
        if row['origin']!='registered_native' or row['market_blind'] is not True:
            raise ValueError('invalid lineage')
        if not row['event'] or row['event']==event or row['event'] in seen:
            raise ValueError('duplicate or target')
        seen.add(row['event'])
        if not clock(row['issued'])<clock(row['start'])<=clock(row['final_available'])<end:
            raise ValueError('clock leakage')
        x,y=row['margin'],row['final_margin']
        if not math.isfinite(x) or type(y) is not int: raise ValueError('nonfinite or invalid')
        if x!=0 and (abs(x)>=20)==(abs(margin)>=20):
            errors.append((y-x)*(1 if x>0 else -1))
    n=len(errors)
    if n<50: return {'state':'HOLD_HISTORY','n':n}
    delta=fmean(errors)*n/(n+50)*(1 if margin>0 else -1)
    return {'state':'SHADOW_ONLY','n':n,'adjustment':delta}
