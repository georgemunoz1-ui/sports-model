"""Synthetic MLS board checks. No live prices, result fitting or forecasts."""
from copy import deepcopy
from datetime import date
import hashlib
import json

import pytest

from scripts import capture_specialist_boards as boards, source_market_review as review
from scripts import source_bettingpros_mls as mls

DAY = date(2027,2,19)
AT = "2027-02-19T19:00:00Z"


def fixture():
    clubs = [dict(id=i,name="Club "+str(i)) for i in range(1,31)]
    players = [dict(id=str(i), name="Club "+str(i), team=dict(abbreviation="C"+str(i))) for i in (1,2)]
    event = dict(id=818, comp_id=128, comp_name="MLS", sport="SOCCER", home="1", visitor="2",
                 scheduled="2027-02-20 00:00:00",status="not_started",participants=players,
                 link="/soccer/matchups/club-two-vs-club-one/")
    def side(team, selection, label, line, cost):
        text = label if team is None else "Club "+team
        return dict(participant=team,selection=selection,label=text,short_label=label,active=True,
                    books=[dict(id=12, lines=[dict(id="12_"+label, main=True,active=True,is_off=False,
                                                    cost=cost,line=line,updated="no timezone")])])
    money = [side("1","","C1",1,110),side(None,"draw","Draw",1,250),side("2","","C2",1,180)]
    total = [side(None,"under","Under",2.5,-115),side(None,"over","Over",2.5,-105)]
    markets = [dict(id=i,slug=name,sport="SOCCER",category="game-odds",period="game",active=True)
               for i,name in mls.MARKETS.items()]
    offers = [dict(event_id=818,comp_id=128,market_id=mid,participants=deepcopy(members),active=True,selections=s)
              for mid,members,s in ((242,players,money),(243,[],total))]
    return dict(events=[event],offers=offers,game_markets=markets,books=[dict(id=12,display_name="DraftKings")],
                is_overview=True, detail_date=None, sport_settings=dict(sport="SOCCER",
                competitions=[dict(name="MLS",comp_id=128,participants=clubs)]))


def render(fields):
    data = "".join(f"  {key}: {json.dumps(value)},\n" for key,value in fields.items())
    return ("<script>\nlet bp_matchup = {\nsport: 'SOCCER',\ndate: '2027-02-19',\n"+data+"};\n</script>").encode()


def capture(fields,root,request=None,at=AT):
    raw = render(fields)
    route = mls.ROUTE if request is None else boards._detail_route(request)
    path = root/("MLS-"+route+".html")
    path.write_bytes(raw)
    url = mls.index_url(DAY) if request is None else request["fixture"]["url"]
    entry = dict(league="MLS",provider="BettingPros",file=path.name,route=route,url=url,final_url=url,http=200,
                 sha256=hashlib.sha256(raw).hexdigest(),retrieved_utc=at)
    if request is not None:
        entry["index_event"] = request
    entry.update(boards.extract(raw,entry,"MLS",route,DAY))
    entry["status"] = "PARSED" if entry["rows"] else "NO_MATCHED_ROWS"
    return entry


def test_replay_index_and_detail_disjoint_sets(tmp_path):
    p = tmp_path/"specialists"
    p.mkdir()
    data = fixture()
    data["offers"].pop()
    index = capture(data,p)
    request, = index["detail_requests"]
    assert request["markets"] == ["total"]
    detail = capture(dict(fixture(),is_overview=False,detail_date="02/19/2027"),p,request)
    report = dict(pages=[index,detail])
    assert ("MLS","BettingPros-mls-818") in boards.expected_routes(p,report,DAY)
    (p/"report.json").write_text(json.dumps(report))
    game = dict(league="MLS",event_id="MLS:55",home="Club 1",away="Club 2",start="2027-02-20T00:00Z",
                model_id="test",cutoff=AT,forecast_sha256="f"*64,scores=[[1,1],[3,0],[0,1]])
    rows = review.review(tmp_path,[game])["rows"]
    ml, total = rows
    assert ml["american"] == dict(home=110,away=180,draw=250) and ml["model"]["draw"] == pytest.approx(1/3)
    assert total["american"] == dict(over=-105,under=-115) and total["line"] == 2.5
    assert [r["source_sha256"] for r in rows] == [index["sha256"],detail["sha256"]]
    assert all(r["timing"]=="CAPTURED_BY_CUTOFF" and r["price_time"] is None for r in rows)
    assert not review.review(tmp_path,[dict(game,home="Club 2",away="Club 1")])["rows"]
    assert not review.review(tmp_path,[dict(game,start="2027-02-20T00:01Z")])["rows"]
    with pytest.raises(ValueError):
        boards.expected_routes(p,dict(pages=[index]),DAY)
    detail["index_event"]["sha256"] = "f"*64
    with pytest.raises(ValueError,match="INDEX_BINDING"):
        boards.expected_routes(p,report,DAY)


@pytest.mark.parametrize("change", ["draw","prices","personnel","duplicate","wrong_home","inactive","book"])
def test_malformed_1x2_must_not_count(tmp_path,change):
    fields = fixture()
    offer = fields["offers"][0]
    sel = offer["selections"]
    if change == "draw":
        sel.pop(1)
    elif change == "prices":
        sel[1]["books"][0]["lines"][0]["cost"] = 45
    elif change == "personnel":
        offer["player_id"] = "5"
    elif change == "duplicate":
        fields["offers"].append(offer)
    elif change == "wrong_home":
        sel[0]["participant"] = "2"
    elif change == "inactive":
        sel[1]["active"] = False
    elif change == "book":
        sel[1]["books"][0]["id"] = 10
    page = capture(fields,tmp_path)
    assert page["holds"] and [r["market"] for r in page["rows"]] == ["total"]


def test_post_start_formats_are_never_prices(tmp_path):
    data = fixture()
    data["events"][0]["status"] = "closed"
    page = capture(data,tmp_path,at="2027-02-20T03:00:00Z")
    assert page["post_start_format_only"] == {"moneyline":1,"total":1}
    assert not page["rows"] and not page["detail_requests"]
    data["events"][0]["status"] = "not_started"
    assert not capture(data,tmp_path,at="2027-02-20T00:00:00Z")["rows"]


@pytest.mark.parametrize("key,value", [("comp_id",9),("sport","NFL"),("comp_name","Premier League"),
                                      ("scheduled","2027-02-20 07:00:00"),("link","https://example.org/")])
def test_mls_identity_binding(tmp_path,key,value):
    data = fixture()
    data["events"][0][key] = value
    with pytest.raises(ValueError):
        capture(data,tmp_path)


def test_non_mls_and_non_ats(tmp_path):
    data = fixture()
    data["events"][0].update(comp_id=9,comp_name="Premier League")
    assert not capture(data,tmp_path)["rows"]
    data = fixture()
    data["offers"][1].update(market_id=173)
    page = capture(data,tmp_path)
    assert page["spread_status"] == "NO_TWO_WAY_HANDICAP"
    assert [r["market"] for r in page["rows"]] == ["moneyline"]
