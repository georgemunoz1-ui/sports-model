import math
import pytest

from pipelines.cards.paired_brier_uncertainty import paired_brier_uncertainty


def row(d,p,s="NBA",k=0):
    return dict(sport=s,model=f"{s}.control",slate=f"2026-11-{d:02d}",
                event_id=f"{s}:{d}:{k}", source_event_ref=f"source:{s}:{d}:{k}",
                native_run="run-xyz",status="ADMITTED_RETROSPECTIVE_ONLY",
                evidence_cohort=s+"_REUSED_OOS_VS_PUBLISHED_CONSENSUS",
                close_source="CONSENSUS_RESEARCH",side="HOME",market="moneyline",
                settlement="FULL_GAME_OT_WINNER",reference_p_model=p,
                reference_p_market=.6,reference_outcome=1)
controls=dict(NBA="NBA.control",CFB="CFB.control")


def test_matching_and_clustered_precision_are_not_iid_game_precision():
    rows=[row(i,.5 if i<=4 else .7) for i in range(1,9)]
    scored=paired_brier_uncertainty(rows,controls)
    p=scored["overall"]
    assert p["events"]==p["pacific_slates"]==8
    # Four +.09 and four -.07 paired losses. At one game per day the reference
    # sample SEM is .08/sqrt(7). Repeat two distinct fixtures on every day
    # without changing the day-level contrast; measured precision must not grow.
    assert p["delta_brier"]==pytest.approx(.01)
    assert p["slate_cluster_se"]==pytest.approx(.08/math.sqrt(7))
    assert p["interval95"][0]<0<p["interval95"][1]
    doubled=paired_brier_uncertainty(rows+[row(i,.5 if i<=4 else .7,k=1) for i in range(1,9)],controls)
    assert doubled["overall"]["events"]==16
    assert doubled["overall"]["slate_cluster_se"]==p["slate_cluster_se"]
    assert paired_brier_uncertainty(list(reversed(rows)),controls)==scored


def test_unequal_days_and_opposing_sports_are_visible():
    rows=[row(1,.5,k=k) for k in range(5)] + [row(2,.7,s="CFB")]
    scores=paired_brier_uncertainty(rows,controls)
    assert scores["overall"]["delta_brier"]==pytest.approx((5*.09-.07)/6)
    assert scores["overall"]["interval95"] is None
    assert scores["per_sport"]["CFB"]["direction"]=="NATIVE_LOWER_BRIER"
    assert scores["per_sport"]["NBA"]["direction"]=="CONSENSUS_LOWER_BRIER"
    assert scores["per_sport"]["NBA"]["model_id"]=="NBA.control"
    assert paired_brier_uncertainty([],controls)["overall"]["delta_brier"] is None


def test_wrong_arm_event_proxy_and_nondeterminate_outcome_cannot_enter():
    r=row(1,.4)
    for change in ({"model":"other.arm"},{"side":"AWAY"},{"market":"spread"},{"reference_outcome":"P"},
                   {"reference_p_model":float("nan")},{"close_source":"NOT_SAME_SOURCE"},
                   {"reference_p_market":float("inf")}):
        with pytest.raises(ValueError):paired_brier_uncertainty([dict(r,**change)],controls)
    for duplicate in (dict(r),dict(r,event_id="other.fixture")):
        with pytest.raises(ValueError,match="DUPLICATE"):
            paired_brier_uncertainty([r,duplicate],controls)
