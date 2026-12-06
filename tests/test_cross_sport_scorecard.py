import csv
import hashlib
import json
import math
from pathlib import Path
import pytest
from pipelines.cards.cross_sport_scorecard import _norm,score_groups,public_rows,weekly_baseline
from scripts.cross_sport_evaluation import REVIEWED_TABLE


def test_distinct_gaps_and_clv_do_not_depend_on_a_final():
    r=_norm(dict(sport="NFL",market="spread",clv_status="ADMITTED",clv_basis="AUTHENTICATED_SAME_BOOK_EXACT_CONTRACT_NO_VIG",p_open=.52,p_close=.55,clv_model_p_decisive=.60))
    assert [r[k] for k in ("clv_pp","model_minus_cutoff_pp","model_minus_close_pp")]==pytest.approx([3,8,5])
    assert r["push_flag"] is None
    bad=_norm(dict(sport="NFL",clv_status="ADMITTED",clv_pp=99,clv_basis="CONSENSUS"))
    assert bad["clv_status"]=="EXCLUDED" and bad["clv_pp"] is None
    u=_norm(dict(sport="NFL",market="spread",p_novig_close=.55,model="x",close_source="CONSENSUS_RESEARCH"))
    assert u["clv_pp"] is None and u["p_novig_cutoff"] is None


def test_1x2_sanitation_and_no_zero_imputation():
    base=dict(sport="MLS",market="moneyline",model=None,p_market=.3,p_draw=.4,p_away=.3,native_status="NO_NATIVE_FORECAST_BOUND",target="THREE_WAY_REGULATION",outcome="DRAW",source_eligible=True)
    rows=public_rows([base])
    cell=next(r for r in score_groups(rows) if r["cohort"]=="PUBLISHER_CONSENSUS_ONLY")
    assert cell["three_way_decisions"]==cell["three_way_draws"]==1 and cell["three_way_market_brier_sum"]==pytest.approx(.54)
    assert cell["decisive_paired_n"]==0 and cell["push_rate"] is None


def test_weekly_archive_replay_one_table_and_denominators(tmp_path):
    src=REVIEWED_TABLE.parents[2]/"external_review/2026-11-30.json"
    out=tmp_path/"run"
    report=weekly_baseline([src],out,from_table=REVIEWED_TABLE)
    assert {r["sport"] for r in report["coverage"]}=={"NBA","WNBA","CFB","NFL","CBB","MLB","MLS","NHL"}
    assert report["primary"]["pooled_clv_pp"] is report["primary"]["pooled_se_pp"] is None
    assert report["retrospective_probability_check"]["groups"]=={"NBA":2068,"CFB":270}
    assert report["retrospective_probability_check"]["delta_brier"]==pytest.approx(.01407584936)
    assert report["primary"]["admitted_rows"]==0 and report["pooled_filter"]["difference_pp"] is None
    assert report["artifacts"]["evaluation.csv"]["sha256"]==hashlib.sha256((out/"evaluation.csv").read_bytes()).hexdigest()
    notes=(out/"source-notes.md").read_bytes()
    assert hashlib.sha256(notes).hexdigest()==report["source_notes"]["sha256"]
    copy=notes.decode("utf-8")
    assert "descriptive 95% interval: +0.00901 to +0.01914" in copy and "not a confirmatory test" in copy
    assert "significant" not in copy.lower() and "confidence interval" not in copy.lower()
    assert all(a["sha256"] in copy for a in report["artifacts"].values())
    assert "19 margins landed exactly on the recorded spread and 797 did not" in copy
    assert "Authenticated same-cutoff winner observations: **0**" in copy
    assert "contract rows: **0**" in copy and "not estimable" in copy
    with (out/"evaluation.csv").open(newline="") as f:
        rows=list(csv.DictReader(f))
    with (out/"scorecard.csv").open(newline="") as f:
        cells=list(csv.DictReader(f))
    snapshot = [r for r in cells if r["cohort"]=="SPORTING_WINNER_AND_DISPLAYED_PRICE_ONLY"]
    assert sum(int(r["sporting_winner_observed_n"]) for r in snapshot) == 111
    assert sum(int(r["displayed_unmatched_price_pair_n"]) for r in snapshot) == 111
    assert all(float(r["sporting_winner_model_brier"]) >= 0 for r in snapshot)
    assert all(r["decisive_paired_n"] == r["decisive_market_reference_n"] == "0" and not
               (r["same_cohort_market_brier"] or r["brier_delta"]) for r in snapshot)
    nfl=[r for r in rows if r["evidence_cohort"]=="NFL_NATIVE_OOF_VS_RECORDED_UNTIMED_MARKET"]
    assert len(nfl)==2448 and len({r["game_id"] for r in nfl})==816
    assert all(not row["clv_pp"] and not row["p_novig_close"] for row in nfl)
    money=next(r for r in cells if r["cohort"]==nfl[0]["evidence_cohort"] and r["market"]=="moneyline")
    assert int(money["decisive_paired_n"])==815 and float(money["same_cohort_model_brier"])==pytest.approx(.2218855178)
    assert {(r["sport"],r["market"]) for r in cells}>={(s,m) for s in ("MLB","NFL","NBA","CFB","CBB","MLS","WNBA","NHL") for m in ("moneyline","spread","total")}
    nbas=[r for r in cells if r["cohort"]=="NBA_REUSED_OOS_VS_PUBLISHED_CONSENSUS"]
    assert all(int(v["decisive_paired_n"])==2068 for v in nbas) and len(nbas)==3
