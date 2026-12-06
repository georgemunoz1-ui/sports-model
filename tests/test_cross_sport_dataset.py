"""Fixtures simulate independent enrollment on temporary bytes; never enroll real sources here."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from models.common import discrete_research as D
from pipelines.cards import cross_sport_dataset as dataset
from scripts import card_cutoff_evidence as h2


def bundle(root, monkeypatch, *, sport="NBA", pushed=False, variant=None, provider="book", model_writer=None):
    root.mkdir(parents=True, exist_ok=True)
    hashes = {}

    def write(rel, obj):
        file = root / rel
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps(obj))
        hashes[rel] = sha256(file.read_bytes()).hexdigest()
        return hashes[rel]

    cutoff, writer, start, end = ["2026-12-05T" + t + "Z" for t in
                                  ("16:00:00", "16:10:00", "18:00:00", "22:00:00")]
    if model_writer:
        writer=model_writer
    league = sport.lower()
    scope = "FULL_GAME_OT_REGULAR" if league == "nfl" else "FULL_GAME_OT"
    fixture = dict(home_team="Host", away_team="Visitor", start_time_utc=start,
                   event_id="game", model_id="research.v1", forecast_status="FORECAST_GENERATED",
                   model_winner="Visitor", model_p=.625, market_input=False)
    if league == "nfl":
        fixture["winner_probability_basis"] = "CONDITIONAL_DECISIVE"
    card = dict(league=league, card_date="2026-12-05", as_of_utc=cutoff, generated_at_utc=writer,
                forecasts=[fixture])
    write("native.json", card)
    price_sha = write("prices.json", {"book":provider, "game":"game", "home":110, "away":-140})
    result_sha = write("score.json", {"game":"game", "home":24 if pushed else 21, "away":24})
    final = dict(event_id="game", settlement=scope, home="Host", away="Visitor", home_score=24 if pushed else 21,
                 away_score=24, start=start, observed=end, status="FINAL", final_status="FINAL_OFFICIAL",
                 source_sha256=result_sha)
    write("final.json", final)
    pair = [dict(kind="contract", product="moneyline", side=s, settlement=scope, home="Host", away="Visitor",
                 provider=provider, event_start=start, source_sha256=price_sha, line=None, observed=cutoff,
                 retrieved=cutoff, american_odds=a, **({"tie_policy":"REFUND"} if league=="nfl" else {}))
            for s,a in [("HOME",110),("AWAY",-140)]]
    claims = [dict(event_id="game", parent_row_sha256=D.digest(fixture), cutoff_utc=cutoff,
                   snapshot_sha256=D.digest(q), source_sha256=price_sha, source_file="prices.json") for q in pair]
    receipt_sha = write(h2.RECEIPT_PATH, dict(schema="sports.reviewed_cutoff_quotes.v1", verified_contracts=claims))
    monkeypatch.setattr(h2, "REVIEWED_RECEIPTS", h2.REVIEWED_RECEIPTS | {receipt_sha})
    rows = [dict(league=sport, model="research.v1", event="game", side=q["side"].lower(), market="moneyline",
                 phase="pregame", contract_scenario=False, market_input=False, settlement=scope, line=None,
                 slate="2026-12-05", start=start, native_cutoff=cutoff, native_writer=writer,
                 contract_review_writer=writer, p=.375 if i==0 else .625, home="Host", away="Visitor",
                 forecast_sha256=D.digest(card), final_status="FINAL_OFFICIAL", result_sha256=result_sha,
                 result_observed=end, original_quote=deepcopy(q), quote_group=deepcopy(pair),
                 grade="P" if pushed else ("L","W")[i],
                 evidence=dict(native_card="native.json", final_receipt="final.json", final_source="score.json"))
            for i,q in enumerate(pair)]
    if variant:
        for r in rows:
            variant(r)
    export=dict(rows=rows, cross_sport_evidence=dict(schema="sports.cross_sport_evidence.v1",files=hashes.copy()))
    pin = write("export.json", export)
    monkeypatch.setattr(dataset, "REVIEWED_EXPORTS",dataset.REVIEWED_EXPORTS | {pin})
    return root/"export.json"


def test_strict_paired_home_probability_and_single_observation(tmp_path, monkeypatch):
    path = bundle(tmp_path, monkeypatch)
    a, duplicate = dataset.build_table([path])
    assert (a["status"], duplicate["status"]) == ("ADMITTED","DUPLICATE")
    assert a["p_model"] == duplicate["p_model"] == .375 and a["outcome"] == 0
    home, away = 100/210,140/240
    assert a["p_market"] == pytest.approx(home/(home+away))
    assert a["delta_brier"] == pytest.approx(.375**2-a["p_market"]**2)
    assert sum(r["status"]=="ADMITTED" for r in dataset.build_table([path,path]))==1


@pytest.mark.parametrize("mode, reason", [
    ("unreviewed","EXPORT_NOT_INDEPENDENTLY_REVIEWED"), ("unattested","EXACT_QUOTE_ATTESTATIONS_REQUIRED"),
    ("raw_price_changed","EXACT_QUOTE_ATTESTATIONS_REQUIRED"), ("raw_final_changed","EVIDENCE_BYTES_MISMATCH"),
    ("raw_native_changed","EVIDENCE_BYTES_MISMATCH"), ("wrong_book","OUTSIDE_DECLARED_BOOK")])
def test_underlying_bytes_and_external_review_are_mandatory(tmp_path, monkeypatch,mode,reason):
    path=bundle(tmp_path,monkeypatch)
    if mode=="unreviewed":
        monkeypatch.setattr(dataset,"REVIEWED_EXPORTS",frozenset())
    if mode=="unattested":
        monkeypatch.setattr(h2,"REVIEWED_RECEIPTS",frozenset())
    files={"raw_price_changed":"prices.json","raw_final_changed":"score.json","raw_native_changed":"native.json"}
    if mode in files:
        (tmp_path/files[mode]).write_text("{}")
    rows=dataset.build_table([path],book="different" if mode=="wrong_book" else None)
    assert all(reason in r["reasons"] and r["status"]=="EXCLUDED" for r in rows)


@pytest.mark.parametrize("change, reason", [
    (lambda r:r.update(p=.5),"NATIVE_PROBABILITY_MISMATCH"),
    (lambda r:r.update(grade="P"),"FINAL_GRADE_MISMATCH"),
    (lambda r:r.update(start="2026-12-05T15:00:00Z"),"PREGAME_CLOCK_ORDER"),
    (lambda r:r.update(market_input=True),"MARKET_BLIND_NOT_VERIFIED"),
    (lambda r:r.update(league="MLS"),"NO_COMPATIBLE_BINARY_SETTLEMENT"),
    (lambda r:r.update(contract_scenario=True),"NOT_NATIVE_PREGAME"),
    (lambda r:r.update(quote_group=[r["original_quote"]]),"BOTH_ORIGINAL_SIDES_REQUIRED"),
    (lambda r:r["quote_group"][0].update(vintage="CLOSING"),"NOT_SAME_CUTOFF_PRICE")])
def test_false_paired_or_wrongly_oriented_observations_do_not_enter(tmp_path,monkeypatch,change,reason):
    rows=dataset.build_table([bundle(tmp_path,monkeypatch,variant=change)])
    assert all(r["status"]=="EXCLUDED" and reason in r["reasons"] for r in rows)


def test_refunded_tie_once_and_never_a_binary_score(tmp_path,monkeypatch):
    a,b=dataset.build_table([bundle(tmp_path,monkeypatch,sport="NFL",pushed=True)])
    assert a["status"]=="EXCLUDED" and a["reasons"]==["PUSH_OR_TIED_FINAL_EXCLUDED_FROM_BINARY_LOSSES"]
    assert b["status"]=="DUPLICATE" and a["delta_brier"] is None


def test_retained_rolling_export_is_accounted_for_not_admitted():
    archive=Path(__file__).resolve().parents[1]/"data/research/external_review/2026-11-30.json"
    rows=dataset.build_table([archive])
    assert len(rows)==68 and sum(r["market"]=="moneyline" for r in rows)==24
    assert all(r["status"]=="EXCLUDED" and "EXPORT_NOT_INDEPENDENTLY_REVIEWED" in r["reasons"] for r in rows)


def test_ambiguous_book_and_vintage_never_pick_by_score(tmp_path,monkeypatch):
    a = bundle(tmp_path/"a",monkeypatch,provider="book")
    b = bundle(tmp_path/"b",monkeypatch,provider="book2")
    both = dataset.build_table([a,b])
    assert len(both)==4 and all(r["reasons"]==["AMBIGUOUS_FIXTURE_OR_COMPARISON_VINTAGE"] for r in both)
    assert sum(r["status"]=="ADMITTED" for r in dataset.build_table([a,b],book="book"))==1
    later = bundle(tmp_path/"later",monkeypatch,model_writer="2026-12-05T16:11:00Z")
    assert all(r["reasons"]==["AMBIGUOUS_MODEL_VINTAGE"] for r in dataset.build_table([later,a]))
