from datetime import datetime,timedelta,timezone
import numpy as np
from research.c0_cbb_point import weights,fit,predict,features

def test_decay_and_venue():
    assert abs(weights().sum()-1)<1e-12
    assert weights()[0]>weights()[-1]
    assert abs(weights(3).sum()-1)<1e-12
    rows=[dict(x=float(x),venue=v,actual=2*x+3*v) for x in range(-10,11) for v in (0,1)]
    s=fit(rows,0)
    assert abs(s["beta"]-2)<1e-10
    assert abs(s["home_margin_points"]-3)<1e-10
    assert predict(dict(x=0,venue=0),s)==0
    assert predict(dict(x=4,venue=0),s)==-predict(dict(x=-4,venue=0),s)

def test_no_recent_missing_substitution_and_future_mutation():
    day=datetime(2024,11,1,tzinfo=timezone.utc)
    r=[dict(event_id=str(i),season="2024-25",start=day+timedelta(days=3*i),home="h",away="a",home_score=80+i%3,away_score=75,possessions=70.,venue=0,base_margin=5.) for i in range(50)]
    # A future target result cannot alter its own pregame feature values.
    first=features(r)
    rr=[dict(x) for x in r]
    rr[-1]["home_score"]=180
    second=features(rr)
    assert first[-1]["x"]==second[-1]["x"]
    assert first[-1]["home_history"]==second[-1]["home_history"]
    rr[-2]["possessions"]=None
    assert features(rr)[-1]["reason"]=="INCOMPLETE_ADJUSTED_15_GAME_HISTORY"
