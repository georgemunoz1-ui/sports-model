"""Temporary, independently enrolled evidence is never a production trust pin."""
import csv
import json
from hashlib import sha256
from pathlib import Path
import pytest

from models.common import discrete_research as D
from pipelines.cards import cross_sport_clv_dataset as mod
from scripts import card_cutoff_evidence as h2


def fixture(tmp_path, monkeypatch, *, product="moneyline", change=None, enrolled=True):
    files={}
    def save(name,obj):
        p=tmp_path/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps(obj))
        files[name]=sha256(p.read_bytes()).hexdigest()
        return files[name]
    cutoff,writer,selection,close,start,later=["2026-12-05T"+x+"Z" for x in
            ("17:00:00","17:01:00","17:02:00","17:59:59","18:00:00","23:00:00")]
    scope="FULL_GAME_INCLUDING_OVERTIME"
    side,line={"moneyline":("HOME",None),"margin":("AWAY",3),"total":("OVER",140)}[product]
    market={"moneyline":"moneyline","margin":"spread","total":"total"}[product]
    parent=dict(event_id="CBB:15",model_id="v1",home_team="H",away_team="A",start_time_utc=start,
                forecast_status="FORECAST_GENERATED",market_input=False,p_home_win=.6,
                model_input_snapshot={"home_rest":2},explicitly_unconsumed_features=["personnel"])
    if product!="moneyline":
        parent.update(settlement=scope,distributions={
            "margin":dict(support=[-2,3,9],masses=[.6,.2,.2]),
            "total":dict(support=[135,140,148],masses=[.2,.2,.6])})
    card=dict(league="CBB",card_date="2026-12-05",as_of_utc=cutoff,generated_at_utc=writer,forecasts=[parent])
    src=dict(event="15",model="v1",league="CBB",side=side.lower(),line=line,market=market,slate="2026-12-05")
    origin=save("origin.json",{"rows":[src]})
    save("card.json",card)
    sides=(side,mod.OPPOSITE[side])
    policy=None if product=="moneyline" else "REFUND"
    def pair(snap,odds):
        recorded=close if snap=="CLOSE" else cutoff
        source=save(snap+".json",dict(provider="example",sides=sides,odds=odds,observed=recorded))
        return [dict(kind="contract",home="H",away="A",event_start=start,product=product,side=s,
                     provider="example",settlement=scope,line=-line if product=="margin" and j else line,
                     observed=recorded,retrieved=later if snap=="CLOSE" else recorded,source_sha256=source,
                     american_odds=a,tie_policy=policy,vintage=snap) for j,(s,a) in enumerate(zip(sides,odds))]
    entry=pair("AT_CUTOFF",[-110,-110]); closing=pair("CLOSE",[-150,130])
    proofs=[dict(event_id="CBB:15",parent_row_sha256=D.digest(parent),cutoff_utc=cutoff,
                snapshot_sha256=D.digest(q),source_sha256=q["source_sha256"],source_file="AT_CUTOFF.json")
            for q in entry]
    pin=save(h2.RECEIPT_PATH,dict(schema="sports.reviewed_cutoff_quotes.v1",verified_contracts=proofs))
    monkeypatch.setattr(h2,"REVIEWED_RECEIPTS",{pin})
    model="v1"
    if product!="moneyline":
        law=mod.cbb_products(parent)[product]
        save("review.json",dict(phase="pregame",parent_card_sha256=D.digest(card),league="cbb",
             created_at_utc=writer, rows=[dict(event_id="CBB:15",parent_row_sha256=D.digest(parent),
                                                products={product:law})]))
    select=dict(event_id="CBB:15",selector="FROZEN_MODEL_PREFERRED_V1",parent_row_sha256=D.digest(parent),
                model=model,product=product,side=side,line=line,settlement=scope,book="example",writer=selection)
    save("select.json",select)
    rec=dict(phase="pregame",sport="CBB",model=model,market=market,event_id="CBB:15",source_sha256=origin,
             source_index=0,slate="2026-12-05",season="2026-27",start=start,home="H",away="A",side=side,
             line=line,settlement=scope,tie_policy=policy,book="example",close_class="OPERATOR_TRUE_CLOSE",
             cutoff_quotes=entry,closing_quotes=closing,
             pit_usage={"rest":dict(status="CONSUMED",field_path=["home_rest"],observed=cutoff,value_sha256=D.digest(2)),
                        "personnel":dict(status="NOT_CONSUMED")},
             evidence=dict(origin="origin.json",card="card.json",entry_source="AT_CUTOFF.json",selection="select.json",
                           forecast_review="review.json",close_source="CLOSE.json"))
    if change: change(rec)
    evidence=save("receipt.json",dict(schema=mod.SCHEMA,files=files.copy(),records=[rec]))
    monkeypatch.setattr(mod,"REVIEWED_CLV_EVIDENCE",{evidence} if enrolled else set())
    source=dict(status="EXCLUDED",reasons=["NO_FINAL"],sport="CBB",model=model,market=market,event_id="CBB:15",
                slate="2026-12-05",side=side.lower(),source_index=0,source_sha256=origin,
                diagnostic_status="EXCLUDED",p_model=None)
    return source,[tmp_path/"origin.json",tmp_path/"receipt.json"]


@pytest.mark.parametrize("product",["moneyline","margin","total"])
def test_verified_clv_independent_of_final_all_three_markets(tmp_path,monkeypatch,product):
    source,paths=fixture(tmp_path,monkeypatch,product=product)
    [row]=mod.enrich_clv_table([source],paths)
    assert all(row[k]==v for k,v in source.items()) and "clv_status" not in source
    assert row["clv_status"]=="ADMITTED" and row["clv_basis"]==mod.BASIS
    assert row["p_open"]==.5 and row["p_close"]==pytest.approx(.6/(.6+100/230))
    assert row["clv_entry_vs_close_price_ratio"]==pytest.approx((1+100/110)/(1+100/150)-1)
    assert row["clv_conditional_value_at_close"]==pytest.approx((1+100/110)*row["p_close"]-1)
    assert row["clv_unsigned_push_mass"]==pytest.approx(0 if product=="moneyline" else .2)
    assert row["clv_pit_rest"]=="CONSUMED" and row["clv_pit_personnel"]=="NOT_CONSUMED"
    assert row["clv_close_retrieved"]>row["clv_close_observed"]
    assert row["clv_naive_even_probability"]==.5 and row["clv_naive_open_to_close_delta"]==0


@pytest.mark.parametrize("quality",["CONSENSUS_RESEARCH","PRESTART_PROXY","PUBLISHER_REPORTED_CLOSE","MISSING"])
def test_typed_nonoperator_prices_never_enter_pool(tmp_path,monkeypatch,quality):
    row,paths=fixture(tmp_path,monkeypatch,change=lambda r:r.update(close_class=quality))
    [r]=mod.enrich_clv_table([row],paths)
    assert r["clv_status"]=="EXCLUDED" and r["clv_close_source"]==quality
    assert r["p_close"] is None and r["clv_conditional_value_at_close"] is None


@pytest.mark.parametrize("mutate",[
    lambda r:r["closing_quotes"][1].update(line=8),
    lambda r:r["closing_quotes"][1].update(provider="wrong"),
    lambda r:r["closing_quotes"][1].update(observed=None),
    lambda r:r["closing_quotes"][1].update(observed=r["start"]),
    lambda r:r["closing_quotes"][0].update(vintage="NEAR_CLOSE"),
    lambda r:r["closing_quotes"][0].update(home="A",away="H"),
    lambda r:r.update(source_index=2),
    lambda r:r.update(season="2026-27",evidence=dict(r["evidence"],origin="CLOSE.json")),
    lambda r:r.update(pit_usage={"personnel":{"status":"CONSUMED","field_path":["home_rest"],"value_sha256":"bad"}}),
])
def test_nonidentical_unbound_or_late_records_do_not_enter(tmp_path,monkeypatch,mutate):
    row,paths=fixture(tmp_path,monkeypatch,change=mutate)
    [r]=mod.enrich_clv_table([row],paths)
    assert r["clv_status"]=="EXCLUDED" and r["p_close"] is None


def test_neither_caller_pin_nor_label_can_admit_and_raw_bytes_must_match(tmp_path,monkeypatch):
    r,paths=fixture(tmp_path,monkeypatch,enrolled=False)
    assert mod.enrich_clv_table([r],paths)[0]["clv_reasons"]==["CLV_EVIDENCE_NOT_INDEPENDENTLY_ENROLLED"]
    monkeypatch.setattr(mod,"REVIEWED_CLV_EVIDENCE",{sha256(paths[1].read_bytes()).hexdigest()})
    (tmp_path/"CLOSE.json").write_text("{}")
    assert mod.enrich_clv_table([r],paths)[0]["clv_status"]=="EXCLUDED"


def test_actual_versioned_coverage_frame_is_not_reduced_or_promoted():
    base=Path(__file__).resolve().parents[1]
    csvpath=base/"data/research/cross_sport/v1/evaluation.csv"
    raw=base/"data/research/external_review/2026-11-30.json"
    with csvpath.open(newline="") as stream: rows=list(csv.DictReader(stream))
    out=mod.enrich_clv_table(rows,[raw])
    assert len(out)==len(rows)==226
    assert all(all(r[k]==v for k,v in old.items()) for r,old in zip(out,rows))
    assert all(r["clv_status"]=="EXCLUDED" and r["p_close"] is None for r in out)
    assert sum(r["clv_raw_line_known"] and r["market"]!="moneyline" for r in out)==44
