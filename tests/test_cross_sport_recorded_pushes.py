"""Verify actual encoded values: blank = unknown, False = observed off line."""
import csv

from pipelines.cards.cross_sport_scorecard import _norm, _source_counts, emit_csv, score_groups
from pipelines.cards.nfl_historical_benchmark import COHORT, historical_rows


def test_nfl_row_and_group_csv_push_fields_roundtrip(tmp_path):
    rows=[_norm(r) for r in historical_rows()]
    emit_csv(tmp_path/"events.csv",rows)
    with (tmp_path/"events.csv").open(newline="") as f:
        decoded=list(csv.DictReader(f))
    emit_csv(tmp_path/"groups.csv",score_groups(rows))
    with (tmp_path/"groups.csv").open(newline="") as f:
        cells={r["market"]:r for r in csv.DictReader(f) if r["cohort"]==COHORT}
    assert len(decoded)==2448 and all(r["push_verified"]=="" for r in decoded)
    for market,n in (("spread",19),("total",5)):
        group=[r for r in decoded if r["market"]==market]
        assert sum(r["push_recorded"]=="True" for r in group)==n
        assert sum(r["push_recorded"]=="False" for r in group)==816-n
        assert all(r["push_recorded_basis"] for r in group)
        assert cells[market]["push_recorded_count"]==str(n)
        assert cells[market]["push_recorded_known_n"]=="816"
        assert cells[market]["push_verified_count"]=="" and cells[market]["push_verified_known_n"]=="0"
        # A recorded cohort with all-negative flags has a REAL observed zero.
        negatives=[r for r in group if r["push_recorded"]=="False"]
        counts=_source_counts(negatives,market)
        assert counts["push_recorded_count"]==0 and counts["push_recorded_known_n"]==816-n
    ml=[r for r in decoded if r["market"]=="moneyline"]
    assert sum(r["recorded_line_arithmetic_push"]=="True" for r in ml)==1
    assert all(r["push_recorded"]==r["push_recorded_basis"]=="" for r in ml)
    assert cells["moneyline"]["push_recorded_count"]=="" and cells["moneyline"]["push_recorded_known_n"]=="0"


def test_ineligible_price_offer_does_not_gain_a_push_when_serialized(tmp_path):
    offer=_norm(dict(sport="NFL",market="spread",evidence_cohort="UNAUTHENTICATED_OFFER",
                source_grade="P",push_flag=True,push_recorded=True,push_verified=True,
                recorded_line_score_difference=0,clv_status="EXCLUDED"))
    emit_csv(tmp_path/"offer.csv",[offer])
    with (tmp_path/"offer.csv").open(newline="") as f:
        [r]=csv.DictReader(f)
    assert r["push_recorded"]==r["push_verified"]==""
    stats=_source_counts([r],"spread")
    assert stats["raw_reported_push_source_rows"]==1 and stats["arithmetic_line_equal_n"]==1
    assert stats["push_recorded_count"] is None and stats["push_verified_count"] is None
    assert stats["push_recorded_known_n"]==stats["push_verified_known_n"]==0
