"""Observed native cells cannot certify census, pricing, a different arm or issuance."""
from scripts import daily_card_workflow as w
from scripts import daily_card_product_coverage as pc
from models.common import discrete_research as d


DAY="2026-12-05"
CUT=DAY+"T16:00:00Z"
STAMP=DAY+"T16:01:00Z"
TIP=DAY+"T17:00:00Z"


def fixture(lg="cbb"):
    event=lg.upper()+":10"
    row=dict(event_id=event,home_team="H",away_team="A",start_time_utc=TIP,forecast_status="FORECAST_GENERATED",
             model_id="original.winner",model_winner="H",model_p=.55,p_home_win=.55,p_home_win_sim=.55,
             home_margin=3.,total=139.,projected_margin=3.,projected_total=139.,
             settlement="FULL_GAME_INCLUDING_OVERTIME",distributions={"margin":{"support":[3],"masses":[1.]}})
    card=dict(league=lg, date=DAY,as_of_utc=CUT,generated_at_utc=STAMP,scheduled=1,forecasts=[row])
    law=row["distributions"]["margin"]
    margin=dict(law, league=lg, product="margin", model_id=row["model_id"],
                settlement=row["settlement"], distribution_sha256=d.digest(law))
    review=dict(model_id=row["model_id"],status=row["forecast_status"],timing="PRE_START",
                _review_writer=STAMP, products={"margin":margin},contracts=[])
    return card,dict(verified_event_ids=[event]),{event:review}


def test_one_missing_law_keeps_valid_sibling_and_unpriced_point():
    card,stage,rr=fixture()
    s=pc.assess("cbb",DAY,card,stage,rr,[])
    assert s["complete_observed_products"]==dict(winner=1,margin=1,total=0)
    assert s["observed_native_points"]==dict(margin=1,total=1)
    assert s["rows"][0]["missing_products"]==["total"] and s["verified_score_pairs"] is None
    rr["CBB:10"]["_review_writer"]=TIP
    assert pc.assess("cbb",DAY,card,stage,rr,[])["observed_native_laws"]["margin"]==0


def test_an_independent_fixed_parent_law_only_counts_as_research():
    card,stage,rr=fixture("nba")
    row=card["forecasts"][0]
    rr[row["event_id"]]["products"]["margin"]=d.make_distribution(
        [3],[1.],league="nba",product="margin",settlement="FULL_GAME_OT",model_id="research.margin",
        provenance=dict(event_id=row["event_id"],cutoff=CUT,parent_model_id="distinct.fixed_parent",
                        parent_forecast_sha256="1"*64,market_input=False))
    s=pc.assess("nba",DAY,card,stage,rr,[])
    assert s["separate_research_laws"]["margin"]==1 and s["complete_observed_products"]["margin"]==0
    assert s["rows"][0]["products"]["margin"]["law_parent_model_id"]=="distinct.fixed_parent"


def test_green_stages_with_points_only_cannot_return_success(tmp_path,monkeypatch):
    card,stage,rr=fixture()
    for k,v in {"GITHUB_RUN_ID":"313","GITHUB_RUN_ATTEMPT":"1","DOWNLOAD_OUTCOME":"success",
                "NEEDS_JSON":"{}"}.items():monkeypatch.setenv(k,v)
    inp=tmp_path/"inputs";out=tmp_path/"aggregate"
    for lg in ("raw-operational","raw-recovery",*w.LEAGUES):
        root=inp/f"evidence-{lg}-{DAY}-313-1"
        r=dict(stage=lg,date=DAY,run_id="313",run_attempt="1",
               status="ACQUIRED" if lg.startswith("raw-") else w.EMPTY_PROVIDER,action_authority=False)
        if lg=="cbb":
            w.write(root/"card.json",card)
            r.update(stage,status="VERIFIED_NATIVE_OUTPUT",card="card.json",card_sha256=w.digest(root/"card.json"))
        w.write(root/"stage_receipt.json",r)
        w.write(root/"stage_manifest.json",w.manifest(root,"stage_manifest.json"))
    assert w.finalize(DAY,inp,out)==2
    r=w.read(out/"report.json");cov=w.read(out/"product-coverage.json")
    assert r["failed_stages"]==[] and r["delivery_status"]=="DELIVERY_INCOMPLETE"
    assert cov["leagues"]["cbb"]["complete_observed_products"]==dict(winner=1,margin=0,total=0)
    assert cov["manifest_qualified_complete"] is False and cov["leagues"]["mls"]["full_required_census"] is None
    assert w.verify_manifest(out,"manifest.json")["product-coverage.json"]==r["product_coverage_sha256"]


def test_unrepresented_events_and_unverified_scope_do_not_shrink_denominator():
    card,stage,rr=fixture()
    card["scheduled"]=3
    card["forecasts"].append(dict(card["forecasts"][0],event_id="CBB:11",
                                  forecast_status="UNAVAILABLE",reason="OUTSIDE_VERIFIED_D1_PAIR"))
    s=pc.assess("cbb",DAY,card,stage,rr,[])
    assert s["reported_scope_exclusions"]==s["unrepresented_required_slots"]==1
    assert s["missing_from_declared_products"]==dict(winner=2,margin=2,total=3)


def test_wrong_pacific_slate_or_orientation_blocks_every_native_cell():
    for wrong in ({"home_team":"A"},{"start_time_utc":"2026-12-06T09:30:00Z"}):
        card,stage,rr=fixture()
        card["forecasts"][0].update(wrong)
        s=pc.assess("cbb",DAY,card,stage,rr,[])
        assert s["complete_observed_products"]==dict(winner=0,margin=0,total=0)
        assert s["observed_native_points"]==dict(margin=0,total=0)


def test_impossible_negative_total_is_not_a_native_point():
    card,stage,rr=fixture();card["forecasts"][0]["total"]=-1
    s=pc.assess("cbb",DAY,card,stage,rr,[])
    assert s["observed_native_points"]==dict(margin=1,total=0)
