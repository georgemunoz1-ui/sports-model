"""Historical entries demonstrate gated scoring, never prospective admission."""
from copy import deepcopy
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from pipelines.cards import cross_sport_snapshot as S


def names_and_quotes():
    row = S._row("CFB","42","fixture.model","2026-11-27","2026-11-28T01:30:00Z",
                 "Alpha","Bravo","1"*64,0)
    kwargs = dict(p=0.7, home_odds=-195, away_odds=170, scores=(7,14),
                  cutoff="2026-11-27T21:00:00Z",writer="2026-11-27T21:10:00Z",
                  retrieval="2026-11-27T23:05:00Z", book="Draft Kings",
                  parent="b"*64, quote_hash="c"*64,settlement="FULL_GAME_OT")
    return row,kwargs


def test_empirical_home_score_is_diagnostic_and_uses_two_raw_american_prices():
    row,kwargs = names_and_quotes()
    row.update(S._evaluate(row,**kwargs))
    no_vig=(195/295)/((195/295)+(100/270))
    assert row["status"]=="EXCLUDED" and row["p_market"] is None
    assert row["diagnostic_status"]=="ADMITTED"
    assert row["diagnostic_outcome"] == 0
    assert row["diagnostic_p_market"] == pytest.approx(no_vig)
    assert row["diagnostic_delta_brier"] == pytest.approx(.7**2-no_vig**2)


@pytest.mark.parametrize("key,value,reason", [
    ("scores",(14,14),"PUSH_OR_TIED"), ("retrieval","2026-11-28T01:30:00Z","PREGAME"),
    ("writer","2026-11-27T20:00:00Z","PREGAME"),
    ("home_odds",None,"UNPRICED"), ("book","different","BOOK"),
    ("settlement","REGULATION_ONLY","SETTLEMENT_SCOPE"),
])
def test_noncomparable_rows_do_not_supply_paired_scores(key,value,reason):
    row,kw=names_and_quotes()
    kw[key]=value
    with pytest.raises(ValueError,match=reason):
        S._evaluate(row,**kw)


def test_decisive_nfl_final_is_not_proof_of_two_way_void_terms():
    row,kw=names_and_quotes()
    row.update(sport="NFL")
    with pytest.raises(ValueError,match="TIE_REFUND"):
        S._evaluate(row,**kw)


def test_exact_espn_team_alias_checks_orientation_not_just_pair():
    row,_=names_and_quotes()
    comp={"id":"42","status":{"type":{"completed":True,"name":"STATUS_FINAL"}},
          "competitors":[{"homeAway":"home","team":{"displayName":"Alpha Cats","location":"Alpha"},"score":7},
                         {"homeAway":"away","team":{"displayName":"Bravo Dogs","location":"Bravo"},"score":14}]}
    assert S._espn_final(comp,row,"42")== (7,14)
    row["home"],row["away"]=row["away"],row["home"]
    with pytest.raises(ValueError,match="ORIENTATION"):
        S._espn_final(comp,row,"42")


def test_no_caller_named_or_self_declared_hash_enrollment(tmp_path):
    path = tmp_path/"November-27-End-of-Night-Evidence.zip"
    with ZipFile(path,"w") as z:
        z.writestr("frozen/receipt.json",json.dumps({"status":"VERIFIED","digest":S.NOV27}))
    with pytest.raises(ValueError,match="UNREVIEWED_SNAPSHOT_ARCHIVE"):
        S.annotate_diagnostics([], [path])


def test_unreviewed_or_duplicate_input_does_not_promote_or_mutate_primary():
    strict=[dict(source="arbitrary.json",status="EXCLUDED",delta_brier=None,reasons=["UNREVIEWED"])]
    initial=deepcopy(strict)
    rows=S.annotate_diagnostics(strict,[])
    assert strict==initial and rows[0]["diagnostic_status"]=="EXCLUDED" and rows[0]["status"]=="EXCLUDED"
    assert rows[0]["diagnostic_reasons"]==["SOURCE_NOT_ENROLLED_IN_HISTORICAL_SNAPSHOT"]


def test_duplicate_home_side_cannot_resolve_two_way_quote():
    with pytest.raises(ValueError,match="AMBIGUOUS"):
        S._pair([{"side":"home"},{"side":"home"},{"side":"away"}],"side")


def test_archived_panel_replay_preserves_census_and_evidence_roles(tmp_path,monkeypatch):
    import csv
    import io
    f={"event_id":"CFB:42","league":"CFB","start_pt":"2026-11-28T01:30:00Z",
       "home":"Alpha","away":"Bravo","model":"fixture.model","p_home":.7,
       "cutoff":"2026-11-27T21:00:00Z","writer":"2026-11-27T21:10:00Z","status":"DIAGNOSTIC",
       "quotes":{"scope":"full-game displayed on event summary; house rules unverified",
                 "identity_ok":True,"event_id":"CFB:42","start_utc":"2026-11-28T01:30:00Z",
                 "book":"Draft Kings","retrieved_at_utc":"2026-11-27T23:05:00Z",
                 "source_sha256":"c"*64,"ml_home":-150,"ml_away":150,
                 "markets":{"ml":{"home":{"no_vig":.6}}}}}
    g=dict(league="CFB",home="Alpha",away="Bravo",model="fixture.model",event_id=f["event_id"],
           final_verified="True",score_by_team_corroborated="True",strict_exclusion_detail="",
           start_pt=f["start_pt"],forecast_writer=f["writer"],quote_hash="c"*64,
           original_parent_hash="a"*64,home_final=14,away_final=7,home_team_score=14,away_team_score=7)
    body=io.StringIO(); writer=csv.DictWriter(body,fieldnames=list(g));writer.writeheader();writer.writerow(g)
    path=tmp_path/"synthetic.zip"
    with ZipFile(path,"w") as z:
        z.writestr("result27/November-27-Game-Grades.csv",body.getvalue())
        z.writestr("frozen/November-27-Early-Pregame-Card.json",json.dumps({
            "metadata":{"slate":"2026-11-27"},
            "rows":[f,dict(f,event_id="CFB:43",status="SCHEDULE HOLD")]}))
    pin=S._hash(path.read_bytes())
    monkeypatch.setattr(S,"NOV27",pin)
    monkeypatch.setattr(S,"PINS",frozenset((pin,)))
    admitted, held = S.annotate_diagnostics([], [path,path])
    assert admitted["diagnostic_status"]=="ADMITTED" and admitted["diagnostic_p_market"]==pytest.approx(.6)
    assert admitted["status"]==held["status"]=="EXCLUDED"
    assert held["diagnostic_reasons"]==["HELD_OR_UNSUPPORTED_NATIVE"]
    assert held.get("diagnostic_outcome") is None
