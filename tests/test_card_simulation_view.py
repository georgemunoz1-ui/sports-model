from hashlib import sha256
import json

import numpy as np
import pytest

from scripts import card_simulation_view as view
from scripts import card_cutoff_evidence as evidence
from models.common import discrete_research as D
from scripts.daily_card_workflow import LEAGUES

CLOCK = "2026-12-05T18:00:00Z"
START = "2026-12-05T20:00:00Z"
SCOPE = "FULL_GAME_INCLUDING_OVERTIME"
SRC = "a"*64


def fixture():
    return dict(event_id="CBB:123", home_team="H", away_team="A", start_time_utc=START,
                home_margin=3, model_id="cbb.test.v1", settlement=SCOPE)


def quote(side="HOME", **changes):
    q = dict(product="margin", side=side, line=-3 if side == "HOME" else 3,
             provider="Book", american_odds=-110, home="H", away="A", kind="contract",
             observed=CLOCK, retrieved=CLOCK, settlement=SCOPE, event_start=START, source_sha256=SRC)
    return {"snapshot": dict(q, **changes)}


def contracts(quotes, *, product="margin", values=(2,3,3,4), hashes=(SRC,)):
    return view.exact_lines("cbb", fixture(), {"contracts":quotes}, product,
                            np.array(values), CLOCK, SCOPE, {D.digest(x["snapshot"]) for x in quotes
                                                       if x["snapshot"]["source_sha256"] in hashes})


def test_integer_push_and_adjacent_half_points_share_draws_and_side_basis():
    rows = {c["side"]: c for c in contracts([quote(), quote("AWAY")])}
    home, away = rows["HOME"], rows["AWAY"]
    assert [(r["line"],r["win"],r["push"],r["loss"]) for r in home["ladder"]] == [
        (-3.5,1,0,3), (-3,1,2,1), (-2.5,3,0,1)]
    assert (home["p_win"],home["p_push"],home["p_decisive"],home["same_cutoff_no_vig_decisive"]) == (.25,.5,.5,.5)
    assert away["threshold"] == 3 and away["p_win"] == home["p_loss"]


def test_all_pushes_are_counted_no_binary_forecast_on_decisive_denominator():
    c, = contracts([quote()], values=(3,3,3))
    assert c["push"] == 3 and c["p_decisive"] is None and c["same_cutoff_no_vig_decisive"] is None


def test_totals_use_their_own_axis_and_opposite_payoff():
    over, under = contracts([quote(side, product="total", line=7) for side in ("OVER","UNDER")],
                            product="total", values=(6,7,8,8))
    assert over["win"] == under["loss"] == 2 and over["push"] == under["push"] == 1


@pytest.mark.parametrize("change", [dict(observed=None, clock_basis="RETRIEVAL_ONLY"),
                                   dict(observed="2026-12-05T17:59:59Z"), dict(vintage="closing"),
                                   dict(line=-3.25), dict(source_sha256="b"*64)])
def test_ineligible_quote_is_never_the_cutoff_line(change):
    assert contracts([quote(**change)]) == []


def test_different_books_and_conflicting_prices_do_not_make_a_pair():
    rows = contracts([quote(),quote("AWAY",provider="Other")])
    assert all(r["same_cutoff_no_vig_decisive"] is None for r in rows)
    row, = contracts([quote(),quote(american_odds=120),quote("AWAY")])
    assert row["side"] == "AWAY" and row["same_cutoff_no_vig_decisive"] is None


def native(tmp_path):
    row = fixture()
    h,a = np.array([6,7,7,8],dtype="<i4"),np.array([4]*4,dtype="<i4")
    path=tmp_path/"123.npz"
    np.savez(path,home=h,away=a)
    sha=lambda p:sha256(p.read_bytes()).hexdigest()
    row["simulation"]=dict(file=path.name,n=4,seed=5,rng="numpy.PCG64",sha256=sha(path),
                           packed_pair_sha256=sha256(np.column_stack((h,a)).tobytes()).hexdigest())
    receipt=dict(card="card.json",card_sha256="f"*64,verified_event_ids=["CBB:123"],retained_paired_draws_verified=4)
    v=tmp_path/"verification.json"
    v.write_text(json.dumps(dict(status="PASS",card_sha256=receipt["card_sha256"],paired_draws_replayed=4,forecasts_replayed=1)))
    return (row, {"contracts":[quote(),quote("AWAY")]},dict(as_of_utc=CLOCK,generated_at_utc=CLOCK),
            receipt,tmp_path,{v.name:sha(v),path.name:sha(path),"source.json":SRC})


def attest(args, monkeypatch):
    row, review, card, _, root, hashes = args
    # Test-only independent enrollment, never an operational pin.
    source=root/"source.json"
    source.write_text(json.dumps([c["snapshot"] for c in review["contracts"]],sort_keys=True))
    raw_hash=sha256(source.read_bytes()).hexdigest()
    hashes[source.name]=raw_hash
    claims=[]
    for c in review["contracts"]:
        q=c["snapshot"]
        q["source_sha256"]=raw_hash
        claims.append(dict(event_id=row["event_id"], parent_row_sha256=D.digest(row),
                           cutoff_utc=card["as_of_utc"], snapshot_sha256=D.digest(q),
                           source_sha256=raw_hash,source_file=source.name))
    receipt=root/evidence.RECEIPT_PATH
    receipt.parent.mkdir()
    receipt.write_text(json.dumps(dict(schema="sports.reviewed_cutoff_quotes.v1",verified_contracts=claims)))
    pin=sha256(receipt.read_bytes()).hexdigest()
    hashes[evidence.RECEIPT_PATH]=pin
    monkeypatch.setattr(evidence,"REVIEWED_RECEIPTS",frozenset([pin]))


def test_stored_draws_bind_event_hash_version_clock_and_render(tmp_path, monkeypatch):
    args=native(tmp_path)
    attest(args,monkeypatch)
    panel=view.panel("cbb",*args)
    assert panel["status"]=="VERIFIED_SCORE_DRAWS"
    assert panel["products"]["margin"]["central_50"] == [2,3]
    assert panel["products"]["total"]["median"] == 11
    html=view.render("2026-12-05",[panel])
    assert "outcome ranges" in html and "hypothetical" in html and "Push 2 (50.00%)" in html
    args[0]["simulation"]["file"]="../123.npz"
    assert view.panel("cbb",*args)["status"]=="POINT_ONLY"
    args[0]["simulation"]["file"]="123.npz"
    (tmp_path/"123.npz").write_bytes(b"edited")
    assert "products" not in view.panel("cbb",*args)


@pytest.mark.parametrize("league", LEAGUES)
def test_all_families_withhold_panels_for_binary_only_held_or_poststart(league,tmp_path):
    args=native(tmp_path)
    args[0].update(simulation={"binary":{"count":100000}},projected_total=11)
    assert view.panel(league,*args)["status"]=="POINT_ONLY"
    args[2]["generated_at_utc"]=START
    assert "products" not in view.panel(league,*args)
    args[3]["verified_event_ids"]=[]
    assert view.panel(league,*args)["status"]=="NO_VERIFIED_FORECAST"


@pytest.mark.parametrize("league", ["mls","nfl"])
def test_semantic_score_adapter_checks_arm_orientation_and_hashes(league,tmp_path):
    from pipelines.cards import semantic_identity as sem
    from models.common import discrete_research as D
    row=fixture()
    row.update(event_id=league.upper()+":42", diagnostics={"selected_arm":"combined"})
    engine={"mls":"INDEPENDENT_POISSON_REGULATION","nfl":"NFL_BINARY_AND_COMBINED_JOINT_KERNEL"}[league]
    components={k:{"procedure_id":k} for k in ("feature","calibration")}
    identity=sem._identity(league,row,CLOCK,row["model_id"],{}, {},4,engine,components)
    sem._decorate(row,identity,{},components)
    h,a=np.array([3,2,2,0]),np.array([0,0,2,1])
    if league=="mls":
        arrays=dict(home_goals=h,away_goals=a)
        sim=dict(joint_scores=engine, seed=int(identity["identity_sha256"][:16],16),count=4)
    else:
        arrays=dict(score_draws=np.column_stack((h,a)))
        distribution="OUTCOME_ALIGNED_FINAL_SCORE_KERNEL_V2"
        sim=dict(joint_scores=dict(distribution=distribution, n=4,target="FINAL_SCORE_INCLUDING_OVERTIME",
                                   sha256=sha256(arrays["score_draws"].tobytes()).hexdigest(),
                                   seed=int(D.digest(dict(identity=identity["identity_sha256"],distribution=distribution,n=4))[:16],16)))
    row["simulation"]=sim
    folder=tmp_path/"draws"/(row["event_id"].replace(":","_")+".semantic-v2")
    folder.mkdir(parents=True)
    hashes={}
    sim["draw_sha256"]={}
    for k,array in arrays.items():
        path=folder/(k+".npy")
        np.save(path,array)
        hashes[path.relative_to(tmp_path).as_posix()]=sha256(path.read_bytes()).hexdigest()
        sim["draw_sha256"][k]=sha256(array.tobytes()).hexdigest()
    args=(row,{},dict(as_of_utc=CLOCK,generated_at_utc=CLOCK),
          dict(card="card.json",card_sha256=SRC,verified_event_ids=[row["event_id"]]),tmp_path,hashes)
    p=view.panel(league,*args)
    assert p["status"]=="VERIFIED_SCORE_DRAWS" and p["products"]["margin"]["median"]==0
    sim["draw_sha256"][next(iter(arrays))]="b"*64
    assert "products" not in view.panel(league,*args)

def test_present_hash_is_not_evidence_of_a_price_or_clock(tmp_path):
    args=native(tmp_path)
    raw=tmp_path/"source.json"
    raw.write_text('{"contains_no_provider_observation":true}')
    key=sha256(raw.read_bytes()).hexdigest()
    args[-1]["source.json"]=key
    for c in args[1]["contracts"]:
        c["snapshot"]["source_sha256"]=key
    panel=view.panel("cbb",*args)
    assert panel["status"]=="VERIFIED_SCORE_DRAWS"
    assert panel["products"]["margin"]["contracts"] == []


@pytest.mark.parametrize("change", ["clock","line","parent","source_bytes","receipt_bytes","unreviewed"])
def test_independently_bound_contract_does_not_survive_changes(tmp_path, monkeypatch, change):
    args=native(tmp_path)
    attest(args,monkeypatch)
    if change=="clock":
        for c in args[1]["contracts"]:c["snapshot"]["observed"]="2026-12-05T17:59:59Z"
    elif change=="line":
        for c in args[1]["contracts"]:c["snapshot"]["line"]*=2
    elif change=="parent":args[0]["home_margin"]=1
    elif change=="source_bytes":(tmp_path/"source.json").write_text("edited")
    elif change=="receipt_bytes":(tmp_path/evidence.RECEIPT_PATH).write_text("{}")
    else:monkeypatch.setattr(evidence,"REVIEWED_RECEIPTS",frozenset())
    p=view.panel("cbb",*args)
    assert p["status"]=="VERIFIED_SCORE_DRAWS" and p["products"]["margin"]["contracts"]==[]


def test_cbb_exact_push_and_side_flip_share_row_and_contract():
    r = fixture()
    r.update(simulation={"n":100}, distributions=dict(
        margin=dict(support=[1], masses=[1]), total=dict(support=[6,7,8], masses=[.399,.2,.401])))
    review = dict(products=view.cbb_products(r), parent_row_sha256=D.digest(r),
                  contracts=[quote("OVER", product="total", line=7)])
    home = np.array([6]*41 + [7]*20 + [8]*39)
    away = np.zeros_like(home)
    audit, = view.native_law_checks("cbb", r, review, home, away)
    assert audit["status"] == "FINITE_SAMPLE_SIDE_FLIP" and audit["law_push"] == audit["sample_push"] == .2
    assert audit["law_decisive"] > .5 > audit["sample_decisive"]
    with pytest.raises(view.AdmissionError, match="COUNT"):
        view.native_law_checks("cbb", r, review, home[:-1], away[:-1])
    with pytest.raises(view.AdmissionError, match="DIVERGENCE"):
        view.native_law_checks("cbb", r, review, np.full_like(home, 7), away)
    assert view.native_law_checks("nfl", r, review, home, away) == []


def test_missing_draw_settlement_fails_closed():
    with pytest.raises(view.AdmissionError, match="COUNT"):
        view.settlement(np.array([2, np.nan]), 2, 1)
