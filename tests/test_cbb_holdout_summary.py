from copy import deepcopy
from datetime import datetime, timezone
import json

import numpy as np
import pytest

from research.cbb_holdout_summary import STUDY, summarize


def pending():
    return json.loads((STUDY / "dec05_score.json").read_text())


def day_report(day):
    result = pending()
    result.update(date=f"2026-12-{day:02d}", status="FINALIZED")
    result["input_sha256"]["finals"] = "a" * 64
    result["counts"] = dict(
        scheduled=3,
        eligible=3,
        verified_finals=3,
        spread_close=3,
        total_close=1,
        spread_graded=3,
        total_graded=1,
        spread_decisive=2,
        total_decisive=1,
    )
    result["totals"] = []
    result["contracts"] = []
    for i, outcome in enumerate(("loss", "win", "push")):
        eid = f"CBB:{day}/{i}"
        arm = dict(
            crps=3.0,
            bias=2.0,
            absolute_error=2.0,
            pit_lower=0.4,
            pit_upper=0.45,
            central_intervals={
                k: dict(lower=11, upper=19, width=8, hit=True) for k in ("50", "80", "90")
            },
        )
        result["totals"].append(
            dict(
                event_id=eid, actual=16, raw=arm, challenger=dict(arm, crps=1.0 + i), matched_close=i == 0
            )
        )
        contract = dict(
            event_id=eid,
            side="home",
            n_books=2,
            market="spread",
            outcome=outcome,
            raw={"p_decisive": 0.58 if i else 0.4},
            market_benchmark={"p_decisive": 0.57},
            neutral={"p_decisive": 0.5},
            challenger={"p_decisive": 0.6 if i else 0.47},
        )
        result["contracts"].append(contract)
        if i == 0:
            result["contracts"].append(dict(contract, market="total", side="over"))
    return result


def test_actual_opening_and_empty_age_without_imputing_outcomes():
    empty = summarize([])
    assert len(empty["missing_slates"]) == 14
    result = summarize([pending()])
    assert result["counts"]["eligible"] == 102
    assert result["window_complete"] is False
    assert result["ats"]["n"] == result["totals_all_verified"]["n"] == 0
    assert result["closing_total_contracts"]["n_matched_contracts"] == 0
    assert result["closing_total_contracts"]["scores"]["challenger"]["brier"] is None
    assert result["ats"]["high_bin_status"] == "NO_ASSESSED_HIGH_CONFIDENCE_BINS"
    assert result["screen"]["totals_crps_all_upper_below_zero"] is None


def test_paired_deltas_count_matched_markets_pushes_and_full_totals_independently():
    a, b = day_report(5), day_report(6)
    for arm in ("raw", "challenger"):
        b["contracts"][0][arm]["p_decisive"] = 0.22
    result = summarize([b, a])
    assert result["ats"]["n"] == 4
    assert result["totals_all_verified"]["n"] == 6
    assert result["totals_at_matched_total_close"]["n"] == 2
    delta = result["ats"]["challenger_minus"]["neutral"]["brier"]
    actual = np.mean([0.47**2, 0.4**2, 0.22**2, 0.4**2]) - 0.25
    assert delta["mean"] == pytest.approx(actual)
    assert delta["slate_bootstrap_95"][0] <= actual <= delta["slate_bootstrap_95"][1]
    assert result["totals_all_verified"]["challenger_minus_raw_crps"]["mean"] == -1
    assert result["totals_at_matched_total_close"]["challenger_minus_raw_crps"]["mean"] == -2
    assert result["screen"]["ats_brier_vs_neutral_upper_below_minus_0_005"] is None
    assert result["screen"]["totals_crps_all_upper_below_zero"] is None
    assert sum(result["totals_all_verified"]["arms"]["raw"]["pit_decile_fraction"]) == pytest.approx(1)


def test_closing_total_scores_use_the_same_decisive_games_for_every_arm():
    reports = [day_report(d) for d in range(5, 9)]
    cases = [("loss", 0.4, 0.5), ("win", 0.7, 0.6), ("push", 0.6, 0.5), ("win", None, 0.6)]
    for report, (outcome, p, market_p) in zip(reports, cases):
        over = next(r for r in report["contracts"] if r["market"] == "total")
        over.update(outcome=outcome, challenger={"p_decisive": p}, market_benchmark={"p_decisive": market_p})
        report["counts"]["total_decisive"] = int(outcome != "push")
    result = summarize(reports)
    scores = result["closing_total_contracts"]
    assert scores["side"] == "over" and scores["n_matched_contracts"] == 4
    assert scores["side_outcomes"] == {"win": 2, "push": 1, "loss": 1}
    assert scores["n_matched_decisive_contracts"] == 3 and scores["n_undefined_conditional"] == 1
    assert scores["n"] == scores["slates"] == 2
    assert scores["scores"]["challenger"]["brier"] == pytest.approx((0.4**2 + 0.3**2) / 2)
    assert scores["scores"]["challenger"]["log_loss"] == pytest.approx(-np.mean(np.log([0.6, 0.7])))
    expected = {
        "brier": np.mean([0.4**2 - 0.5**2, 0.3**2 - 0.4**2]),
        "log_loss": np.mean(np.log([0.5 / 0.6, 0.6 / 0.7])),
    }
    for metric, value in expected.items():
        delta = scores["challenger_minus"]["market_benchmark"][metric]
        assert delta["mean"] == pytest.approx(value)
        assert delta["slate_bootstrap_95"][0] <= value <= delta["slate_bootstrap_95"][1]
    assert result["totals_all_verified"]["n"] == 12
    assert result["totals_at_matched_total_close"]["n"] == 4


def test_once_complete_uncertainty_stays_scoped_and_never_grants_release():
    result = summarize(
        [day_report(d) for d in range(5, 19)], now=datetime(2026, 12, 20, tzinfo=timezone.utc)
    )
    assert result["window_complete"]
    assert result["ats"]["n"] == 28
    assert result["screen"]["ats_50_decisive_multiple_slates"] is False
    assert result["screen"]["totals_crps_all_upper_below_zero"] is True
    assert result["decision"] == "HOLD" and result["action_authority"] is False
    single = summarize([day_report(5)])
    assert single["totals_all_verified"]["challenger_minus_raw_crps"]["slate_bootstrap_95"] is None


def test_reject_duplicate_scope_receipt_and_invalid_denominators():
    a = day_report(5)
    for bad in (
        [a, a],
        [dict(a, date="2026-12-19")],
        [dict(a, input_sha256={**a["input_sha256"], "total_model": "0" * 64})],
        [dict(a, counts={**a["counts"], "total_graded": 0})],
    ):
        with pytest.raises(ValueError):
            summarize(bad)
    b = deepcopy(a)
    b["totals"][0]["matched_close"] = False
    with pytest.raises(ValueError, match="MATCH"):
        summarize([b])
    b = day_report(6)
    for r in b["contracts"] + b["totals"]:
        r["event_id"] = r["event_id"].replace("CBB:6/", "CBB:5/")
    with pytest.raises(ValueError, match="DUPLICATE"):
        summarize([a, b])


def test_completed_window_keeps_low_home_probabilities_and_unassessed_high_bins_explicit():
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    reports = [day_report(d) for d in range(5, 19)]
    assert (
        summarize(reports, now=now)["ats_screen_assessment"]["status"]
        == "INSUFFICIENT_DECISIVE_GAMES_OR_SLATES"
    )
    # Two further unique decisive spread games on each date. All forecasts fall
    # in the 50–60% preferred-side bin; some home probabilities are below 50%.
    for day in reports:
        for index in range(2):
            new_id = day["date"] + "-extra-" + str(index)
            game = dict(day["totals"][0], event_id=new_id, matched_close=False)
            day["totals"].append(game)
            day["contracts"].append(dict(day["contracts"][0], event_id=new_id))
        for row in day["contracts"]:
            if row["market"] == "spread":
                row["challenger"] = {"p_decisive": 0.47 if row["outcome"] == "loss" else 0.55}
        for k in (
            "scheduled",
            "eligible",
            "verified_finals",
            "spread_close",
            "spread_graded",
            "spread_decisive",
        ):
            day["counts"][k] += 2
    result = summarize(reports, now=now)
    assert result["ats"]["n"] == 56
    assert result["ats_screen_assessment"]["status"] == "INCOMPLETE_CALIBRATION_OR_EFFECT_EVIDENCE"
    key = "ats_eligible_high_confidence_bins_within_10pp"
    assert result["screen"][key] is None and key in result["ats_screen_assessment"]["unassessed"]
    bins = result["ats"]["calibration"]["challenger"]["signed_home_probability_bins"]
    assert bins[4]["games"] == 42 and bins[4]["observed_home_rate"] == 0
    assert bins[5]["games"] == 14
    assert result["ats"]["calibration"]["challenger"]["preferred_side_bins"][0]["games"] == 56
