from datetime import datetime,timedelta,timezone
import math
import pytest
from models.common import discrete_research as D
from models.experiments import cbb_v2_challenger as C, nhl_goalie_mixture_v1 as N

def test_rolling_15_recency_cutoff_and_no_future():
    t=datetime(2026,1,10,tzinfo=timezone.utc)
    rows=[dict(event_id=str(i),start=t-timedelta(days=20-i),available=t-timedelta(days=19-i),residual=i) for i in range(19)]
    rows.append(dict(event_id="future",start=t,available=t+timedelta(hours=3),residual=99999))
    r=C.rolling_bias(rows,cutoff=t)
    assert r["source_event_ids"]==[str(i) for i in range(18,3,-1)]
    assert math.isclose(sum(r["weights"]),1)
    assert r["weights"][0]>r["weights"][-1]
    assert 11<r["bias"]<18
    with pytest.raises(ValueError,match="INSUFFICIENT"):C.rolling_bias(rows[:14],cutoff=t)
    with pytest.raises(ValueError,match="IDENTITY"):C.rolling_bias(rows+[rows[0]],cutoff=t)

def test_literal_interaction_and_swap():
    assert C.matchup_rate(105,10,4)==113
    # Strong offense against negative defensive strength reduces the
    # interaction under the literal plus-sign formula; don't conceal it.
    assert C.matchup_rate(105,10,-4)==117
    a=C.interaction_margin(105,112,100,103,110,72)
    b=C.interaction_margin(105,103,110,112,100,72)
    assert math.isclose(a["shift"],-b["shift"],abs_tol=1e-10)
    assert C.interaction_margin(105,105,105,105,105,70)["shift"]==0

def test_goalie_margin_mixture_and_clock():
    cut="2026-12-10T12:00:00Z";event="NHL:fixture"
    parent=D.make_distribution([-2,-1,1,2],[.1,.4,.4,.1],league="nhl",product="margin",
        settlement="FULL_GAME_OT_SO_PLUS_ONE",model_id="test.parent",provenance={"event_id":event,"cutoff":cut})
    def obs(side,status):
        return dict(event_id=event,side=side,team_id=side,candidate_id=side+"-1",alternative_id=side+"-2",status=status,
            source_sha256="a"*64,observed_at_utc="2026-12-10T10:00:00Z",retrieved_at_utc="2026-12-10T11:00:00Z")
    h,a=obs("home","CONFIRMED"),obs("away","BACKUP")
    r=N.hypothetical_mixture(parent,event_id=event,cutoff=cut,home=h,away=a)
    x,p=D.validate(r["distribution"])
    assert 0 not in x and math.isclose(sum(p),1)
    assert math.isclose(r["mean_margin"],.35*((2*.7-1)-(2*.1-1)),abs_tol=1e-10)
    assert len(r["scenario_details"])==4 and not r["registration_eligible"]
    assert math.isclose(sum(s["weight"] for s in r["scenario_details"]),1)
    with pytest.raises(ValueError,match="FUTURE"):N.hypothetical_mixture(parent,event_id=event,cutoff=cut,home={**h,"retrieved_at_utc":"2026-12-10T13:00:00Z"},away=a)
    with pytest.raises(ValueError,match="IDENTITY"):N.hypothetical_mixture(parent,event_id=event,cutoff=cut,home={**h,"alternative_id":h["candidate_id"]},away=a)
    with pytest.raises(ValueError,match="EVENT"):N.hypothetical_mixture(parent,event_id="NHL:wrong",cutoff=cut,home=h,away=a)
