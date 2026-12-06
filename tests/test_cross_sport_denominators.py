"""Market-specific denominator arithmetic from retained sources, separate from operator grades."""
import pytest

from pipelines.cards.cross_sport_scorecard import historical_inputs, nfl_denominator_audit, score_groups
from pipelines.cards.nfl_historical_benchmark import COHORT


def test_actual_nfl_archive_does_not_conflate_moneyline_spread_total_or_point_samples():
    rows=[r for r in historical_inputs() if r["evidence_cohort"]==COHORT]
    audit=nfl_denominator_audit(rows)
    assert audit["unique_games"]==816 and audit["seasons"]==[2023,2024,2025]
    assert audit["external_replay_membership"]=="NOT_RECONCILED"
    ml,ats,total=(audit["market_counts"][k] for k in ("moneyline","spread","total"))
    assert all(x["source_event_n"]==816 for x in (ml,ats,total))
    assert (ml["observed_tied_final_n"],ml["observed_decisive_final_n"],ml["binary_model_market_scored_n"])==(1,815,815)
    assert ml["arithmetic_line_comparison_n"]==0 and ml["arithmetic_line_non_equal_n"] is None
    assert (ats["arithmetic_line_comparison_n"],ats["arithmetic_line_equal_n"],ats["arithmetic_line_non_equal_n"])==(816,19,797)
    assert (total["arithmetic_line_comparison_n"],total["arithmetic_line_equal_n"],total["arithmetic_line_non_equal_n"])==(816,5,811)
    assert all(x["paired_point_mae_n"]==816 and x["binary_model_market_scored_n"]==0 for x in (ats,total))
    assert all(x["operator_push_count"] is None and x["operator_wpl_verified_n"]==0 for x in (ml,ats,total))
    cells=[c for c in score_groups(rows) if c["cohort"]==COHORT]
    spread=next(c for c in cells if c["market"]=="spread")
    assert spread["paired_point_error_n"]==816 and spread["model_mae"]==pytest.approx(
            sum(r["model_absolute_error"] for r in rows if r["market"]=="spread")/816)
    assert all(c["known_push_status_rows"]==0 and c["push_rate"] is None for c in cells)
    with pytest.raises(ValueError,match="duplicate NFL game"):
        nfl_denominator_audit(rows+[rows[0]])


def test_nba_published_line_arithmetic_is_not_an_authenticated_refund():
    x=dict(sport="NBA",market="total",model_id="model",evidence_cohort="RECONSTRUCTED_NBA_POINT_VS_PUBLISHED_BOOK_CLOSE",
           actual=200,market_implied_point=200,push_flag=True,model_absolute_error=2,market_absolute_error=0)
    cell=next(c for c in score_groups([x]) if c["cohort"]==x["evidence_cohort"])
    assert cell["arithmetic_line_equal_n"]==1 and cell["operator_wins"] is None
    assert cell["pushes"] is None and cell["push_rate"] is None and cell["paired_point_error_n"]==1


def test_all_scopes_label_market_and_unknown_denominators():
    cells=score_groups([])
    assert len(cells)==24
    assert all(c["market_label"] and c["population_unit"] and c["binary_denominator_basis"]
               and c["point_denominator_basis"] and c["tie_push_basis"] and c["operator_wpl_basis"] for c in cells)
    assert all(c["pushes"] is None and c["raw_reported_push_source_rows"] is None
               and c["observed_tied_final_n"] is None and c["arithmetic_line_equal_n"] is None for c in cells)
