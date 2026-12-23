from urllib.error import HTTPError
from unittest.mock import patch
import pytest
from scripts import capture_public_book_board as sbr, source_pass_readback as readback
from scripts.source_market_review import same_team, _match


def offer(**kwargs):
    base = dict(origin="initial", route="RESEARCH", event="12", league="CBB", provider="SportsLine",
                period="FG", market="ATS", kind="PRESTART_RETRIEVAL_ONLY", operator="a",
                american=dict(home=-110,away=-110),line=-4.5)
    return {**base, **kwargs}


def test_pass_overlap_repricing_and_layer_priority():
    rows=[offer(),offer(origin="initial_to_native",route="NATIVE_PAIRS"),
          offer(origin="refresh",line=-5),offer(origin="refresh",provider="SBR",line=-4),
          offer(kind="REPORTED_OPEN"),offer(origin="refresh",route="DIRECT_NATIVE",operator="b")]
    r=readback.summarize(rows)
    assert (r["initial_only"],r["both"],r["refresh_only"])==(1,1,2)
    assert r["unique_offers"]==4 and r["unique_operator_keys"]==3 and r["repriced_offers"]==1
    assert r["native_union"]==2 and r["research_also_native"]==1 and r["research_only"]==2
    assert len(r["differing_terms_across_publishers"])==1
    assert sum(b["offers"] for b in r["by_book"])==4
    assert readback.summarize([])["native_union"]==0


def test_row_provenance_and_clock():
    row=offer(model_id="x",cutoff="2026-12-23T13:00Z",event_id="12",forecast_sha256="a"*64,
              source_sha256="f"*64, captured_at="2026-12-23T12:42Z", timing="CAPTURED_BY_CUTOFF",
              status="DIAGNOSTIC",conflict=False)
    e=dict(row,layer="dashboard",use="NATIVE_PAIRS",board_date_et="2026-12-23",compared_rows=[0],
           trusted=True,start="2026-12-23T14:00Z")
    doc=dict(leagues=dict(CBB=dict(events=[e],markets=dict(compared=1))))
    def run(**edits):
        reports={"dashboard":{"2026-12-23":{"rows":[dict(row,**edits)]}}}
        return list(readback.observations(doc,reports,"initial"))
    assert run()[0]["route"]=="NATIVE_PAIRS"
    for mutation in (dict(source_sha256=""), dict(conflict=True),dict(cutoff="2026-12-23T14:00Z"),
                     dict(captured_at="2026-12-23T13:01Z"),dict(forecast_sha256="b"*64),dict(period="1H")):
        with pytest.raises(ValueError):
            run(**mutation)
    e["trusted"]=False
    with pytest.raises(ValueError, match="OFFER_COUNT"):
        run()


def test_cbb_full_name_only_with_exact_clocks():
    for long,short in [("Connecticut Huskies","UConn Huskies"),("New Jersey Tech Highlanders","NJIT Highlanders")]:
        assert same_team("CBB",long,short) and not same_team("CFB",long,short)
        assert not same_team("CBB",long.split()[0],short)
        g=dict(league="CBB",home=short,away="Visitors",start="2026-12-23T18:00Z")
        q=dict(home_id=5,away_id=6,start=g["start"])
        names={"5":[long],"6":["Visitors"]}
        def match(**changes):
            return _match([g],"SportsLine",dict(league="CBB"),names,dict(q,**changes))
        assert match()==(0,None)
        assert match(away_id=5,home_id=6)[1]=="REVERSED_ORIENTATION"
        assert match(start="2026-12-23T18:01Z")[1]=="START_UNRESOLVED"
        assert match(home_id=10)[1]=="PROVIDER_TEAM_ID_UNRESOLVED"


@pytest.mark.parametrize("code,tries",[(502,2),(503,2),(429,1),(403,1),(401,1)])
def test_one_transient_retry(code,tries):
    url="https://example.org/feed"
    rec={}
    with patch.object(sbr,"urlopen",side_effect=[HTTPError(url,code,"",{},None), "ok"]) as get, \
         patch.object(sbr.time,"sleep"):
        if tries==2:
            assert sbr._response(url,rec)=="ok" and rec["retry"]["status"]==code
        else:
            with pytest.raises(HTTPError):
                sbr._response(url,rec)
        assert get.call_count==tries
