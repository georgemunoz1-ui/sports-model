import datetime
import math

import pytest

from pipelines.cards.cross_sport_pool import fit_pool


def row(sport, event, day, model="A", p=.6, q=.5, y=1):
    return dict(sport=sport, model=model, event_id=str(event),
                slate=(datetime.date(2020,1,1)+datetime.timedelta(days=day)).isoformat(),
                p_model=p, p_market=q, outcome=y)


def test_common_unit_is_unique_event_not_sport_or_number_of_forecasts():
    # 10 better forecasts vs 2 worse; a sport-equal mean or a row-equal mean
    # would report different values after adding a second arm to ONLY sport B.
    rows=[row("A",i,i,p=1) for i in range(10)]
    rows += [row("B",i,i,p=0) for i in range(2)]
    dup=[dict(r,model="twin") for r in rows if r["sport"]=="B"]
    result=fit_pool(rows+dup,bootstrap_reps=99)
    target=(-.25*10+.75*2)/12
    assert result["n_rows"]==14 and result["n_events"]==12
    assert result["pooled_delta"]==pytest.approx(target)
    assert result["pooled_interval95"]==pytest.approx(fit_pool(rows,bootstrap_reps=99)["pooled_interval95"])
    mix=sum(m["shrunk_delta"]*m["event_weight"] for m in result["model_rows"])
    assert mix/result["n_events"]==pytest.approx(target)
    assert all(s["simultaneous_vs_pool_interval95"] is None for s in result["sport_rows"])


def test_one_or_no_sport_not_a_cross_sport_fit():
    assert fit_pool([])["pooled_delta"] is None
    r=fit_pool([row("NBA",1,0)])
    assert r["status"]=="ONE_SPORT_ONLY" and r["pooled_delta"] is None
    assert r["model_rows"][0]["effect_status"]=="ALIASED_WITH_SPORT"
    assert r["tau2_sport"] is None and r["tau2_model_within_sport"] is None


def test_arms_of_single_event_must_share_grade_slate_and_market():
    a=row("A",1,0)
    for k,v in [("slate","2020-02-01"),("p_market",.65),("outcome",0)]:
        with pytest.raises(ValueError,match="inconsistent"):
            fit_pool([a,dict(a,model="B",**{k:v})])
    with pytest.raises(ValueError,match="duplicate"):
        fit_pool([a,a])
    for v in [float("nan"),float("inf"),-1,1.01,True]:
        with pytest.raises(ValueError):
            fit_pool([dict(a,p_model=v)])


def test_shared_block_noise_is_not_evidence_of_heterogeneity():
    # Small opposite signed apparent mean differences are dwarfed by noise.
    rows=[row(s,i,i,p=p, y=i%2) for i in range(17) for s,p in (("A",.8),("B",.2))]
    fit=fit_pool(rows,bootstrap_reps=159)
    assert fit["tau2_sport"]==0
    assert all(s["shrunk_delta"]==pytest.approx(fit["pooled_delta"]) for s in fit["sport_rows"])
    assert all(s["simultaneous_vs_pool_interval95"][0]<0<s["simultaneous_vs_pool_interval95"][1]
               for s in fit["sport_rows"])
    # Joint resampling preserves exact cancellation in the grand mean.
    assert fit["pooled_interval95"] is None
    assert "NO_OBSERVED_POOLED_BLOCK_VARIATION" in fit["interval_exclusions"]
    assert fit==fit_pool(reversed(rows),bootstrap_reps=159)


def test_distinct_levels_and_simultaneous_intervals_survive_a_clear_signal():
    rows=[row(s,i,i,m,p+(i%2)*.02) for i in range(24) for s,m,p in
          (("A","one",.9),("A","two",.8),("B","one",.3),("B","two",.4))]
    fit=fit_pool(rows,bootstrap_reps=299)
    assert fit["tau2_sport"]>0 and fit["tau2_model_within_sport"]>0
    a,b=fit["sport_rows"]
    assert a["simultaneous_vs_pool_interval95"][1]<0<b["simultaneous_vs_pool_interval95"][0]
    assert len({x["shrunk_delta"] for x in fit["model_rows"]})==4
    assert all(x["effect_status"]=="ESTIMATED" for x in fit["model_rows"])
    assert math.isclose(sum(x["shrunk_delta"]*x["events"] for x in fit["sport_rows"])
                        /fit["n_events"],fit["pooled_delta"])


@pytest.mark.parametrize("sparse_day",[0,20])
def test_single_slate_sport_keeps_weight_without_erasing_replicated_sports(sparse_day):
    rows = [row(s,i,i,m,p+(i%2)*.01) for i in range(12) for s,m,p in
            (("A","A1",.8),("A","A2",.7),("B","B1",.3))]
    base = fit_pool(rows,bootstrap_reps=99)
    # An extreme, unreplicated sport on either an existing or a new slate.
    mixed = fit_pool(rows+[row("C",1,sparse_day,"C1",0)],bootstrap_reps=99)
    assert mixed["pooled_delta"] == pytest.approx((24*base["pooled_delta"]+.75)/25)
    assert mixed["sport_shrinkage_reference"] == pytest.approx(base["pooled_delta"])
    assert mixed["tau2_sport"] == pytest.approx(base["tau2_sport"])
    assert mixed["tau2_model_within_sport"] == pytest.approx(base["tau2_model_within_sport"])
    for a,b in zip(base["sport_rows"],mixed["sport_rows"]):
        assert a["shrunk_delta"] == pytest.approx(b["shrunk_delta"])
    assert mixed["sport_rows"][-1]["shrunk_delta"] is None
    assert mixed["model_rows"][-1]["shrunk_delta"] is None
    assert mixed["pooled_interval95"] is None and mixed["n_replicated_sports"] == 2
    assert all(r["simultaneous_vs_pool_interval95"] is None for r in mixed["sport_rows"])


def test_sparse_model_does_not_erase_its_replicated_siblings():
    rows = [row(s,i,i,m,p+(i%2)*.01) for i in range(12) for s,m,p in
            (("A","A1",.8),("A","A2",.7),("B","B1",.3))]
    fit = fit_pool(rows+[row("A","extra",0,"sparse",0)],bootstrap_reps=99)
    a, _, = fit["sport_rows"]
    m1,m2,sparse,_ = fit["model_rows"]
    assert sparse["shrunk_delta"] is None and sparse["effect_status"] == "INSUFFICIENT_REPLICATION"
    assert all(r["effect_status"] == "ESTIMATED" for r in (m1,m2))
    # Replicated models preserve their within-subset weighted mean after
    # applying the sport shrinkage, without estimating a sparse model contrast.
    assert (m1["shrunk_delta"]+m2["shrunk_delta"])/2 == pytest.approx(
        a["shrunk_delta"]+(m1["raw_delta"]+m2["raw_delta"])/2-a["raw_delta"])
    assert m1["replicated_model_center_offset"] != 0
