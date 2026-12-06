from hashlib import sha256
import json

import pytest

from pipelines.cards import cross_sport_feature_audit as F

H="d"*64


def enroll(registry, root, doc):
    raw=json.dumps(doc,sort_keys=True).encode()
    h=sha256(raw).hexdigest()
    p=root/h
    p.write_bytes(raw)
    registry[h]=p
    return h


@pytest.fixture
def setup(tmp_path,monkeypatch):
    protocols, packets={},{}
    monkeypatch.setattr(F,"REVIEWED_FILTER_PROTOCOLS",protocols)
    monkeypatch.setattr(F,"REVIEWED_FEATURE_PACKETS",packets)
    monkeypatch.setattr(F.clv,"REVIEWED_CLV_EVIDENCE",{H})
    p=dict(schema="sports.pit_market_filter_protocol.v1",filter="STEAM_AND_RLM",
           endpoint="EVENT_WEIGHTED_FILTER_MINUS_UNFILTERED_CLV_PP",books=["bk1","bk2"],
           market="moneyline",min_probability_move=.02,max_window_seconds=3600,min_opposing_ticket_share=.55,
           min_ticket_count=100,rlm_reference_book="bk1",min_slates=2,min_sports=2,seed=52,
           public_population="sportsbook-panel",registered_at="2026-02-01T00:00:00Z",
           window_start="2026-03-01T00:00:00Z",window_end="2026-07-01T00:00:00Z",independent_anchor_sha256=H)
    protocol=enroll(protocols,tmp_path,p)
    def make(day,sport,move=True,split=True,mutate=None):
        day=f"2026-03-{day:02d}"
        def stamp(t): return day+"T"+t+":00Z"
        def observation(t):return dict(vintage="PREGAME",source_sha256=H,published=stamp(t),retrieved=stamp(t))
        r=dict(sport=sport,event_id=sport+":"+day,model="native.v1",market="moneyline",clv_selected_side="HOME",
               clv_selected_line=None,clv_settlement="FULL_GAME_OT",clv_native_parent_sha256=H,
               clv_cutoff=stamp("18:30"),clv_writer=stamp("18:31"),start=stamp("20:00"),slate=day,
               contract_id=H,clv_status="ADMITTED",clv_receipt_sha256=H,clv_basis=F.clv.BASIS,
               clv_close_source="OPERATOR_TRUE_CLOSE",p_open=.5,p_close=.55 if move else .48)
        binding=F.identity(r);panel={}
        for book in ["bk1","bk2"]:
            def snap(t,prices):return dict(**observation(t),binding=binding,book=book,odds_order="SELECTED_OPPOSITE",
                                           kind="BINARY_SAME_CONTRACT_PAIR",decimal_odds=prices)
            panel[book]=[snap("18:02",[2,2]),snap("18:20",[1.8,2.2] if move else [2,2])]
        doc=dict(schema="sports.pit_feature_packet.v1",protocol_sha256=protocol,binding=binding,
                 independent_anchor_at=stamp("18:26"),independent_anchor_sha256=H,
                 frozen_at=r["clv_writer"],start=r["start"],movement_panel=panel,
                 features={"availability":dict(**observation("18:01"),value_sha256=H),
                    "schedule":dict(**observation("18:01"),value_sha256=H,consumed={
                       "parent_sha256":H,"model":"native.v1","value_sha256":H,"feature_path":["rest_days"],"runner_lineage_sha256":H})})
        if split:
            doc["public_split"]=dict(**observation("18:10"),binding=binding,kind="TICKET_COUNTS",
                                     population="sportsbook-panel",selected_tickets=40,opposing_tickets=60)
        if mutate: mutate(doc)
        r["feature_packet_sha256"]=enroll(packets,tmp_path,doc)
        return r
    return make


def test_unverified_labels_and_close_do_not_create_features():
    r={"model":"venue-adjusted", "p_close":.9,"steam_flag":True,"rlm_flag":True,"final_margin":10,
       "feature_schedule":"USED","clv_pit_rest":"CONSUMED","price_move":100}
    f=F.feature_columns(r)
    assert {f["feature_"+x] for x in F.CATEGORIES}=={"UNKNOWN"}
    assert f["steam_flag"] is f["rlm_flag"] is f["feature_filter_selected"] is None
    a=F.pooled_filter_audit([r])
    assert a["status"]=="NO_EVALUABLE_FILTER" and a["source_rows"]==1 and a["difference_pp"] is None


def test_consumption_and_filter_are_distinct_and_invariant_to_close(setup):
    r=setup(1,"NBA");f=F.feature_columns(r)
    assert (f["feature_availability"],f["feature_schedule"],f["feature_environment"])==("OBSERVED","USED","UNKNOWN")
    assert f["feature_market_structure"]=="OBSERVED" and f["steam_flag"] and f["rlm_flag"]
    assert F.feature_columns(dict(r,p_close=.01,clv_close_source=None,final_total=300))==f


def test_missing_ticket_counts_is_not_negative_rlm(setup):
    f=F.feature_columns(setup(2,"NHL",split=False))
    assert f["steam_flag"] and f["rlm_flag"] is None and f["feature_filter_selected"] is None


@pytest.mark.parametrize("mutate",[
    lambda d:d["movement_panel"].pop("bk2"),
    lambda d:d["movement_panel"]["bk1"][1].update(vintage="CLOSING"),
    lambda d:d["movement_panel"]["bk1"][0].update(retrieved=d["start"]),
    lambda d:d["public_split"].update(kind="DOLLAR_SHARE"),
    lambda d:d["public_split"].update(retrieved=d["movement_panel"]["bk1"][1]["retrieved"]),
    lambda d:d["movement_panel"]["bk1"][1].update(binding=dict(d["binding"],clv_selected_line=3)),
])
def test_reject_unverified_or_late_filters(setup,mutate):
    f=F.feature_columns(setup(3,"NHL",mutate=mutate))
    assert f["feature_filter_selected"] is None and f["feature_audit_reason"]!="ELIGIBLE_PREGAME_FILTER"


def test_digest_and_native_identity_checked(setup):
    r=setup(4,"NBA")
    assert F.feature_columns(dict(r,model="different"))["feature_audit_reason"]=="EXACT_FROZEN_BINDING_REQUIRED"
    F.REVIEWED_FEATURE_PACKETS[r["feature_packet_sha256"]].write_bytes(b'{}')
    assert F.feature_columns(r)["feature_audit_reason"]=="ENROLLED_BYTES_MISMATCH"


def test_common_population_contrast_and_no_pseudoreplication(setup):
    rows=[setup(1,"NBA"),setup(2,"NHL",move=False),setup(3,"NBA"),setup(4,"NHL",move=False)]
    out=F.pooled_filter_audit(rows)
    assert out["status"]=="DESCRIPTIVE_MATCHED_FILTER_COMPARISON"
    assert (out["source_rows"],out["matched_events"],out["sports"],out["slates"],out["selected_rows"])==(4,4,2,4,2)
    assert out["filtered_clv_pp"]==pytest.approx(2.5) and out["unfiltered_clv_pp"]==pytest.approx(1.5)
    assert out["difference_pp"]==pytest.approx(1.) and len(out["interval95"])==2
    assert F.pooled_filter_audit(rows+rows)["status"]=="INVALID_EVALUATION_PANEL"
    assert F.pooled_filter_audit(rows[:1])["status"]=="INSUFFICIENT_MATCHED_FILTER_COVERAGE"
