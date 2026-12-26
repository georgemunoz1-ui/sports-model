import numpy as np
import pandas as pd
import pytest

from scripts.v3_spread_engine import V3SpreadEngine, margin_and_residual, settlement_probabilities, CLOSE_SCOPE, ASOF_SCOPE
from research.v3_cbb_spread_study import replay, parse_close

def panel():
    rows=[]
    for year in (2023,2024):
        for i,x in enumerate(np.linspace(-30,30,40)):
            start=pd.Timestamp(f"{year}-02-01",tz="UTC")+pd.Timedelta(days=i)
            rows.append(dict(event_id=f"CBB:{year}{i}",start_utc=start.isoformat(),
               result_available_proxy_utc=(start+pd.Timedelta(hours=48)).isoformat(),
               incumbent_margin=x,actual_margin=int(round(x*1.15+(-1)**i*4)) or 1,
               market_spread=-round(x*2)/2,book="DraftKings",quote_scope=CLOSE_SCOPE))
    return pd.DataFrame(rows)

def test_sign_and_cover():
    assert margin_and_residual(1,10,-7.5)==(-6.5,2.5)
    assert margin_and_residual(-1,-10,7.5)==(6.5,-2.5)
    p=settlement_probabilities(1,-7.5,11.8)
    assert p["p_home_cover"]<.5 and p["p_push"]==0
    assert settlement_probabilities(1,-7.5,7)["p_home_cover"]<p["p_home_cover"]
    assert sum(p.values())==pytest.approx(1)
    assert settlement_probabilities(3,-3,12)["p_push"]>0
    assert settlement_probabilities(0,0,12)["p_push"]==0
    assert settlement_probabilities(-3,3,12)["p_home_cover"]==pytest.approx(settlement_probabilities(3,-3,12)["p_away_cover"])

def test_location_is_market_blind_and_chronology():
    f=panel();e=V3SpreadEngine().fit(f)
    a=e.predict_adjusted_margin(f)
    assert np.allclose(a,e.predict_adjusted_margin(f.assign(market_spread=99)))
    assert e.sigma>0 and e.calibration["n"]==40
    assert e.shadow_extension(f.iloc[:1])[0]["v3_market_adjusted_spread"] is None
    with pytest.raises(ValueError,match="LOOKAHEAD"):
        e.fit(f.assign(result_available_proxy_utc="2025-03-01T00:00:00Z"))
    with pytest.raises(ValueError,match="DUPLICATE"):
        e.fit(pd.concat([f,f.iloc[:1]]))

def test_market_residual_and_shadow_firewall():
    f=panel()
    e=V3SpreadEngine("D",market_scope=CLOSE_SCOPE).fit(f)
    assert e.beta_1 is not None
    assert np.isfinite(e.predict_adjusted_margin(f)).all()
    assert e.shadow_extension(f.iloc[:1])[0]["status"]=="HOLD_AS_OF_FIT_REQUIRED"
    s=V3SpreadEngine("D_SPLINE",market_scope=CLOSE_SCOPE)
    g=f.assign(market_spread=f.market_spread+np.linspace(-4,4,len(f)))
    g["market_spread"]=np.round(g.market_spread*2)/2
    assert np.isfinite(s.fit(g).predict_adjusted_margin(g)).all()
    with pytest.raises(ValueError,match="SCOPE"):
        e.predict_adjusted_margin(f.assign(quote_scope=ASOF_SCOPE))
    h=f.assign(quote_scope=ASOF_SCOPE,quote_observed_utc="2025-01-01T00:00:00Z",
      quote_received_utc="2025-01-01T00:00:01Z",cutoff_utc="2023-01-01T00:00:00Z")
    with pytest.raises(ValueError,match="QUOTE_LOOKAHEAD"):
        V3SpreadEngine("D",market_scope=ASOF_SCOPE).fit(h)

def test_published_close_parser():
    import json
    row=dict(event_id="CBB:123",start_utc="2023-01-02T00:00:00Z",home_id="1",away_id="2")
    comp=dict(id="123",date=row["start_utc"],competitors=[dict(homeAway="home",id="1"),dict(homeAway="away",id="2")])
    side=lambda line:dict(close=dict(pointSpread=dict(american=str(line)),spread=dict(american="-110")))
    odds=dict(pageCount=1,count=1,items=[dict(provider=dict(id="100",name="Draft Kings"),homeTeamOdds=side(-7.5),awayTeamOdds=side(7.5))])
    raw=lambda x:json.dumps(x).encode()
    q=parse_close(row,raw(comp),raw(odds))
    assert q["market_spread"]==-7.5 and q["quote_observed_utc"] is None
    with pytest.raises(ValueError,match="IDENTITY"):
        parse_close(dict(row,home_id="2"),raw(comp),raw(odds))
