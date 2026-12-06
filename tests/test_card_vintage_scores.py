import pytest
from scripts.card_vintage_scores import summary
from scripts.rolling_external_review import scores, GRADEABLE_FINAL_STATUSES

T="2026-12-05T15:00:00Z"
C="2026-12-05T17:59:59Z"
S="2026-12-05T18:00:00Z"
def case(event,grade):
    def quotes(clock, vintage, home_odds):
        return [dict(kind="contract", home="H", away="A", event_start=S, product="margin",
                     provider="Book", observed=clock,retrieved=clock, vintage=vintage,
                     source_sha256="a"*64, side=side, line=line, american_odds=odds,
                     settlement="FULL_GAME_OT") for side,line,odds in
                [("HOME",-3,home_odds),("AWAY",3,100)]]
    q=quotes(T,"SAME_CUTOFF",-100)
    r=dict(phase="pregame",league="nba",market="spread",model="Test",scope="research",
           settlement="FULL_GAME_OT",side="home",line=-3,price={"provider":"Book"},
           event=event,start=S,native_cutoff=T,native_writer=T,forecast_sha256="d"*64,
           contract_review_writer=T,result_sha256="e"*64,final_status="OFFICIAL",
           result_observed="2026-12-05T21:30:00Z", original_quote=q[0],
           home="H",away="A",quote_group=q,p=.75,grade=grade)
    return r,[dict(event_id=event,snapshot=x) for x in quotes(C,"CLOSING",-200)]


def test_close_is_scored_on_its_own_exact_contracts_and_pushes_are_disclosed():
    w,wc=case("1","W")
    p,pc=case("2","P")
    rows=summary([w,p],wc+pc,scores,GRADEABLE_FINAL_STATUSES)
    daily,close=rows
    assert (daily["matched"],daily["decisive"],daily["pushes"]) == (2,1,1)
    assert daily["market_brier"] == .25 and close["market_brier"] != .25
    assert daily["model_brier"] == close["model_brier"] == .0625
    w["quote_group"]=[]
    for q in wc:q["snapshot"]["line"] *= 2
    daily,close=summary([w],wc,scores,GRADEABLE_FINAL_STATUSES)
    assert daily["matched"] == close["matched"] == 0


def test_retrieval_only_and_poststart_do_not_fill_either_lane():
    r,c=case("1","L")
    r["quote_group"][0]["observed"]=None
    c[0]["snapshot"].update(observed=S,retrieved=S)
    assert all(x["matched"] == 0 for x in summary([r],c,scores,GRADEABLE_FINAL_STATUSES))

@pytest.mark.parametrize("mark", [{"cohort":"CLOSING"}, {"cohort":" RETROSPECTIVE_CLOSE "},
    {"cohort":"PRESTART_PROXY"}, {"cohort":"CLOSING", "vintage":"SAME_CUTOFF"},
    {"cohort":"SAME_CUTOFF", "vintage":"CLOSING"}, {"vintage":"UNVERIFIED"}])
def test_mislabeled_or_proxy_quote_on_one_side_cannot_score_as_daily(mark):
    r,close=case("vintage-control","W")
    q=r["quote_group"][1]
    q.pop("vintage")
    q.update(mark)
    daily,retro=summary([r],close,scores,GRADEABLE_FINAL_STATUSES)
    assert daily["matched"]==0 and daily["market_brier"] is None
    assert retro["matched"]==1 and retro["decisive"]==1


def test_opposing_close_with_conflicting_cohort_does_not_form_a_pair():
    r,close=case("close-control","P")
    close[1]["snapshot"]["cohort"]="AT_CUTOFF"
    daily,retro=summary([r],close,scores,GRADEABLE_FINAL_STATUSES)
    assert daily["pushes"]==1 and daily["decisive"]==0
    assert retro["matched"]==0

def test_matching_pair_does_not_rescue_a_different_closing_original():
    r,close=case("different-original","W")
    r["original_quote"]={**r["quote_group"][0],"cohort":"CLOSING"}
    daily,retro=summary([r],close,scores,GRADEABLE_FINAL_STATUSES)
    assert (daily["matched"], retro["matched"])==(0,1)
