"""Exploratory CLV tests use invented prices, never evaluation evidence."""
import numpy as np
import pytest

from pipelines.cards.cross_sport_clv_pool import BASIS, fit_clv_pool


def row(s, day, model, market, delta, *, contract=None, eid=None):
    return dict(sport=s, slate=f"2026-11-{day:02d}", event_id=eid or f"{s}:{day}",
                model=model, market=market, contract_id=contract or f"{market}:{model}",
                p_open=.5, p_close=.5+delta/100, clv_status="ADMITTED", clv_basis=BASIS)


def test_closed_and_filtered_with_no_real_pair():
    r=row("NBA",1,"A","moneyline",5)
    out=fit_clv_pool([dict(r, clv_basis="CLOSING_CONSENSUS_TARGET"),
                      dict(r, clv_status="EXCLUDED"), dict(r,clv_status="LEGACY_PROXY")])
    assert out["status"]=="NO_ADMITTED_CLV_PAIRS"
    assert out["pooled_clv_pp"] is None and out["excluded_rows"]==3


def test_one_event_one_vote_and_no_outcomes_or_model_probabilities():
    r=row("NBA",1,"A","moneyline",4,contract="ml:home")
    easy=[dict(r,model=m,outcome=0,p_model=.99) for m in ("A","B","C")]
    hard=[row("NHL",1,"M","spread",-2)]
    v=fit_clv_pool(easy+hard)
    assert v["n_events"]==2 and v["admitted_rows"]==4 and v["n_slates"]==1
    assert v["pooled_clv_pp"] is None and v["raw_event_mean_pp"]==pytest.approx(1)
    assert v["pooled_interval95_pp"] is None
    assert all(g["adjusted_movement_pp"] is None for g in v["sport_rows"])
    with pytest.raises(ValueError,match="duplicate"):
        fit_clv_pool([r,r])
    with pytest.raises(ValueError,match="inconsistent quote"):
        fit_clv_pool([r,dict(r,model="B",p_close=.60)])


def test_reml_population_mean_distinct_from_unequal_event_mix():
    # Deliberately unequal exposure: even after exact market adjustment, 12x
    # as many NBA events must not make NBA the mean of an exchangeable sport.
    rng=np.random.default_rng(981)
    rows=[]
    for d in range(1,26):
        for s,v,volume in (("NBA",8,12),("NHL",-4,1),("NFL",-4,1)):
            for m,a in (("A",2),("B",-2)):
                for k,offset in (("moneyline",3),("spread",-3)):
                    shock=rng.normal(scale=.4)
                    for i in range(volume):
                        rows.append(row(s,d,m,k,v+a+offset+shock, eid=f"{s}:{d}:{i}"))
    fit=fit_clv_pool(rows)
    assert fit["status"]=="DESCRIPTIVE_REML_POPULATION_ESTIMATE"
    assert fit["raw_event_mean_pp"] > 6.
    assert abs(fit["pooled_clv_pp"]) < .4 and fit["pooled_se_pp"]>1.
    assert fit["pooled_interval95_pp"][0] < 0 < fit["pooled_interval95_pp"][1]
    assert fit["target_market_weights"]=={"moneyline":.5,"spread":.5}
    means={g["market"]:g["population_market_mean_pp"] for g in fit["market_rows"]}
    assert means["moneyline"]-means["spread"] == pytest.approx(6.,abs=.3)
    assert fit["variance_components_pp2"]["model_within_sport"]>0
    assert all(g["status"]=="ESTIMATED" for g in fit["model_rows"])


def test_isolated_and_insufficiently_replicated_groups_are_explicit():
    rows=[row(s,d,"A",k,v) for d in range(1,12)
          for s,k,v in (("NBA","spread",2),("NHL","spread",1),("CFB","total",20))]
    fit=fit_clv_pool(rows)
    assert fit["pooled_interval95_pp"] is None and fit["pooled_clv_pp"] is None
    assert fit["status"]=="MARKET_SPORT_OVERLAP_REQUIRED"
    assert fit["raw_event_mean_pp"]==pytest.approx(23/3)
    assert all(g["status"]=="ALIASED_WITH_SPORT" for g in fit["model_rows"])
    assert fit_clv_pool(rows[:1])["status"]=="ONE_SPORT_ONLY"
    # Exact replay of numerically identical moves across all slates cannot
    # manufacture a standard error by diagonal jitter or an IID assumption.
    assert fit_clv_pool([dict(r,market="moneyline") for r in rows])["status"]=="CLUSTER_COVARIANCE_NOT_IDENTIFIABLE"


def test_single_model_per_sport_fits_combined_effect_only():
    rng=np.random.default_rng(18)
    rows=[row(s,d,"single","moneyline",v+rng.normal(scale=.25))
          for d in range(1,20) for s,v in (("NBA",3),("CFB",1),("NHL",-1),("MLS",-3))]
    fit=fit_clv_pool(rows)
    assert fit["pooled_se_pp"] > .5
    assert fit["variance_components_pp2"]["model_within_sport"] is None
    assert all(g["status"]=="ALIASED_WITH_SPORT" for g in fit["model_rows"])
