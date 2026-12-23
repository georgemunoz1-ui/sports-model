import io
import numpy as np
import pytest
from scripts import source_native_laws as n, source_workflow as sw, source_run_audit as audit
from scripts import source_pass_readback as readback, source_early_markets as early, source_timing as timing
from scripts.source_market_review import _law


def test_settlement_with_push():
    m=dict(support=[-4,3,8],masses=[.25,.5,.25])
    result=n.settle(m,"ATS",-3)
    assert result["model"]=={"home":.5,"away":.5} and result["push"]==.5
    assert n.settle(m,"ATS",3)["model"]=={"home":.75,"away":.25}
    t=dict(support=[120,130,140],masses=[.25,.5,.25])
    assert n.settle(t,"TOTAL",130)["push"]==.5
    assert n.settle(t,"TOTAL",129.5)["model"]=={"over":.75,"under":.25}
    with pytest.raises(ValueError,match="DECISIVE"):
        n.settle(dict(support=[4],masses=[1]),"ATS",-4)


@pytest.mark.parametrize("points,masses", [([0],[1]), ([2,2],[.5,.5]), ([1.0],[1]), ([1],[True]),
    ([2],[.8]), ([2],[float("nan")]), ([-2,3],[1.2,-.2]), ([1,-2],[.5,.5]), ([1,2],[1])])
def test_bad_distribution(points,masses):
    with pytest.raises(ValueError,match="PMF_DOMAIN"):
        n.settle(dict(support=points,masses=masses),"ATS",1)


def college_stage():
    x=dict(h="4",a="2",hn="H",an="A",utc="2026-12-24T01:00Z",neutral=False,id="5",d1=True)
    model=dict(model_id=n.CBB)
    h=np.array([68,70]*50000,dtype=np.int16)
    a=np.array([72,62]*50000,dtype=np.int16)
    buf=io.BytesIO()
    np.savez_compressed(buf,home=h,away=a)
    raw=buf.getvalue()
    def load(path,digest):
        assert path=="native/5.npz" and n.native.sha(raw)==digest
        return raw
    row=dict(event_id="CBB:5",home_team="H",away_team="A",start_time_utc=x["utc"],
             pregame_cutoff_utc="2026-12-24T00:51Z",model_input_snapshot=x,model_id=n.CBB,
             qualification="NO_PICK",source_status="STATUS_SCHEDULED",input_snapshot_hash=n.digest(x),
             model_state_config_hash=n.digest(model),distribution_input_sha256="f"*64,
             settlement="FULL_GAME_INCLUDING_OVERTIME",forecast_status="FORECAST_GENERATED",
             action_authority=False,p_home_win_sim=.5,p_home_win=.6,
             simulation=dict(n=len(h),file="5.npz",sha256=n.native.sha(raw),
                packed_pair_sha256=n.native.sha(np.column_stack((h,a)).tobytes())),
             distributions=dict(margin=dict(support=[-4,8],masses=[.4,.6]),
                                total=dict(support=[132,140],masses=[.6,.4])))
    card=dict(date="2026-12-23",schema="sports.cbb.shadow_card.v1",market_input=False,
              canonical_registration=False,official_release_eligible=False,action_authority=False,
              model=model,generated_at_utc="2026-12-23T19:30Z",as_of_utc="2026-12-23T19:00Z",
              forecast_count=1,forecasts=[row])
    return card,row,load


def test_cbb_direct_uses_exact_mass_and_requires_binding(monkeypatch,tmp_path):
    card,row,load=college_stage()
    proof=dict(stage="s")
    def stage(root,day,league):
        if league!="cbb":
            raise ValueError("NO_STAGE")
        return dict(card_sha256="e"*64,verified_event_ids=["CBB:5"]),card,load,proof
    monkeypatch.setattr(n.native,"stage",stage)
    trace={"CBB:5":dict(input_snapshot_hash=row["input_snapshot_hash"])}
    monkeypatch.setattr(audit,"_source_trace",lambda *args:("NATIVE_VERIFIED",trace))
    monkeypatch.setattr(sw,"verify_boards",lambda *args:None)
    from scripts import source_market_review
    monkeypatch.setattr(source_market_review,"review",lambda path,selected:selected)
    run=lambda:sw.native_comparisons(card["date"],tmp_path,{card["date"]:tmp_path})
    result=run()
    assert set(result["stages"])=={l.lower() for l in audit.LEAGUES}
    game,=result["reports"][card["date"]]
    assert _law(game,"ML",None,None)["model"]["home"]==.6
    assert _law(game,"TOTAL",138,None)["model"]["over"]==.4
    assert _law(game,"ATS",-7.5,None)["model"]["home"]==.6
    assert game["input_snapshot_hash"]==row["input_snapshot_hash"]
    row["p_home_win"]=.5
    assert run()["stages"]["cbb"]["rejected"]=={"CBB:5":"CBB_WIN_MASS"}
    row["p_home_win"]=.6
    trace.clear()
    assert run()["stages"]["cbb"]["rejected"]=={"CBB:5":"NATIVE_INPUT_TRACE_UNVERIFIED"}
    row["model_input_snapshot"]["neutral"]=True
    with pytest.raises(ValueError,match="INPUT_BINDING"):
        n.college(card,row,load)


def test_qb_away_binary_has_no_spread_or_total():
    flags=np.array([0,0,0,1],dtype=np.uint8)
    b=io.BytesIO()
    np.save(b,flags)
    card=dict(simulation_count=4)
    row=dict(model_id=n.QB,action_status="SHADOW_ONLY",dose=0,diagnostics=dict(market_input=False),
             event_id="2026_16_HOU_PHI",away_team="HOU",home_team="PHI",model_winner="HOU",
             simulation=dict(binary=dict(scope="BINARY_NON_TIE",count=4,
                 home_win_probability=.25,sha256=n.native.sha(flags.tobytes()))),
             grading=dict(analytic_p_home=.2),qb_home_probability=.2,model_p=.8,sim_p=.75)
    data=n.quarterback(card,row,lambda _:b.getvalue())
    game=dict(data,league="NFL",model_id=n.QB)
    assert data["home"]=="Philadelphia Eagles"
    assert _law(game,"ML",None,None)["model"]=={"home":.2,"away":.8}
    for market in ("TOTAL","ATS"):
        with pytest.raises(ValueError,match="NO_RETAINED"):
            _law(game,market,3,None)
    row["qb_home_probability"]=.7
    with pytest.raises(ValueError,match="WIN_BINDING"):
        n.quarterback(card,row,lambda _:b.getvalue())


def test_one_quote_two_consumers_separate_clocks():
    keys=dict(model_id="id",forecast_sha256="a"*64,cutoff="2026-12-23T19:00Z")
    q=dict(keys,league="CBB",operator="book",provider="SportsLine",provider_event_id="same",
           period="FG",market="ML",line=None,kind="REPORTED_OPEN",timing="CAPTURED_BY_CUTOFF",
           status="DIAGNOSTIC",conflict=False,captured_at="2026-12-23T18:55Z",source_sha256="b"*64,
           american={"home":-105,"away":-105},no_vig=dict(home=.5,away=.5),model=dict(home=.4,away=.6),
           gap_pp=dict(home=-10,away=10))
    events,reports,prices=[],{},{}
    for layer,eid in (("dashboard","5"),("native","CBB:5")):
        event=dict(keys,layer=layer,event_id=eid,trusted=True,native_event_id="CBB:5",use="NATIVE_PAIRS",
                   start="2026-12-23T20:00Z")
        events.append(event)
        row=dict(q,event_id=eid)
        reports[layer]={"day":dict(rows=[row])}
        prices[layer,eid]=("day",[(0,row)])
    markets=audit._markets(events,prices)
    doc=dict(leagues=dict(CBB=dict(events=events,markets=markets)))
    first=early._count(reports,doc)["CBB"]
    assert first["compared"]==markets["compared"]==first["both_routes"]==1
    assert first["evaluations"]==markets["evaluations"]==2 and first["events"]==["CBB:5"]
    rows=list(readback.observations(doc,reports,"refresh"))
    assert readback.summarize(rows)["direct_also_imported"]==1
    quote=dict(row,native_cutoff="2026-12-23T18:50Z",event_id="5",start=event["start"],
               native_disposition="COMPARED",native_route="DIRECT_NATIVE",disposition="COMPARED")
    with pytest.raises(ValueError,match="NATIVE_PRICE_CLOCK"):
        timing.native_routes(quote,{"5"})
    quote["native_route"]="NATIVE_PAIRS"
    assert timing.native_routes(quote,{"5"})==(False,True)


def test_bowl_aliases_are_scoped_and_oriented():
    from scripts.source_market_review import _match, same_team
    game=dict(league="CFB",home="Tulane",away="Wyoming",start="2026-12-24T19:30Z")
    q=dict(home="Tulane Green Wave",away="Wyoming Cowboys",start=game["start"])
    match=lambda row:_match([game],"VegasInsider",dict(league="CFB"),{},row)
    assert match(q)[0]==0
    assert match(dict(q,home=q["away"],away=q["home"]))[1]=="REVERSED_ORIENTATION"
    assert match(dict(q,start="2026-12-24T20:00Z"))[0] is None
    assert not same_team("CBB","Wyoming Cowboys","Wyoming")
    assert not same_team("CFB","San Diego State Aztecs","San Diego")
