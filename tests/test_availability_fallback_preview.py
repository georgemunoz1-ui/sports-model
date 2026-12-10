from datetime import datetime,timezone
import pytest
from scripts.availability_fallback_preview import admission
from models.common import discrete_research as D

def test_held_fixture_clock_and_identity():
    t=datetime(2026,12,9,20,tzinfo=timezone.utc)
    e={"event_id":"NHL:1","home_id":"1","away_id":"2","home_team":"H","away_team":"A","start_time_utc":"2026-12-10T00:00:00Z"}
    f={**e,"reason":None}
    h={**e,"evaluation_utc":"2026-12-09T19:59:00Z","reason":"AVAILABILITY_FIT_UNENROLLED",
       "team_report":{"path":"availability/evidence/"+"a"*64,"sha256":"a"*64},"source_hold":None}
    assert admission(f,e,h,t) is None
    with pytest.raises(ValueError, match="GATE_1_2_AVAILABILITY_MISSING"):
        admission(f,e,None,t)
    assert admission(f,{**e,"home_id":"9"},h,t)=="NATIVE_PACKAGE_EVENT_IDENTITY"
    with pytest.raises(ValueError, match="GATE_1_2_AVAILABILITY_HOLD_FROM_FUTURE"):
        admission(f,e,{**h,"evaluation_utc":"2026-12-09T20:01:00Z"},t)
    assert admission(f,e,h,datetime(2026,12,10,tzinfo=timezone.utc))=="POST_START"
    assert admission({**f,"reason":"OUTSIDE_REGULAR_SEASON_MODEL_SCOPE"},e,h,t)=="OUTSIDE_REGULAR_SEASON_MODEL_SCOPE"

def test_conditional_scenario_mixture_not_mean_of_means():
    cutoff="2026-12-09T20:00:00Z"
    def law(m,mid):
        return D.make_distribution([-1,1],m,league="nhl",product="margin",settlement="FULL_GAME_OT_SO_PLUS_ONE",model_id=mid,provenance={"event_id":"NHL:1","cutoff":cutoff})
    rows=[dict(scenario_id=f"goalie_{i}",source_sha256="a"*64,observed_at_utc="2026-12-09T19:00:00Z",retrieved_at_utc="2026-12-09T19:30:00Z",weight=w,distribution=law(m,f"test.scenario.{i}")) for i,(w,m) in enumerate(((.6,[.3,.7]),(.4,[.6,.4])))]
    mix=D.mix(rows,cutoff=cutoff,model_id="test.scenario.mixture")
    assert abs(mix["masses"][1]-.58)<1e-12
