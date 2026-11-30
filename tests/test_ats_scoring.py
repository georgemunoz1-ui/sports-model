"""Acceptance tests for ats.scoring — hand-computed independent oracles."""
import math

import pytest

from ats.scoring import (LOG_LOSS_50, PILOT_WEIGHTS, brier_binary, brier_three,
                         conditional_binary, distribution_crps, log_loss_binary,
                         matched_brier_reward, matched_reward,
                         score_claim_probabilities, weighted_composite)


# ---------------------------------------------------------------------------
# brier_three (unconditional; pushes are their own outcome)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("p_cover,p_push,p_loss,result,expected", [
    # Perfect cover call: (1-1)^2 + (0-0)^2 + (0-0)^2 = 0
    (1.0, 0.0, 0.0, "COVER", 0.0),
    # Perfectly wrong cover call: (0-1)^2 + 0 + (1-0)^2 = 2
    (0.0, 0.0, 1.0, "COVER", 2.0),
    # Push realized against (0.5, 0.0, 0.5):
    # (0.5-0)^2 + (0-1)^2 + (0.5-0)^2 = 0.25 + 1 + 0.25 = 1.5
    (0.5, 0.0, 0.5, "PUSH", 1.5),
    # Uniform (1/3 each): two cells (1/3)^2 and one cell (2/3)^2
    # = 2/9 + 4/9 = 6/9 = 2/3, for every realized outcome.
    (1 / 3, 1 / 3, 1 / 3, "COVER", 2 / 3),
    (1 / 3, 1 / 3, 1 / 3, "PUSH", 2 / 3),
    (1 / 3, 1 / 3, 1 / 3, "LOSS", 2 / 3),
    # (0.4, 0.2, 0.4) with COVER realized: (0.4-1)^2 + 0.2^2 + 0.4^2
    # = 0.36 + 0.04 + 0.16 = 0.56
    (0.4, 0.2, 0.4, "COVER", 0.56),
    # (0.4, 0.2, 0.4) with PUSH realized: 0.4^2 + (0.2-1)^2 + 0.4^2
    # = 0.16 + 0.64 + 0.16 = 0.96
    (0.4, 0.2, 0.4, "PUSH", 0.96),
])
def test_brier_three_hand_computed(p_cover, p_push, p_loss, result, expected):
    assert brier_three(p_cover, p_push, p_loss, result) == pytest.approx(expected)


def test_brier_three_rejects_bad_inputs():
    with pytest.raises(ValueError, match="PROBABILITY_INVALID"):
        brier_three(1.2, 0.0, 0.0, "COVER")
    with pytest.raises(ValueError, match="PROBABILITY_INVALID"):
        brier_three(float("nan"), 0.0, 0.0, "COVER")
    with pytest.raises(ValueError, match="RESULT_INVALID"):
        brier_three(0.5, 0.0, 0.5, "HALF_WIN")


# ---------------------------------------------------------------------------
# conditional_binary
# ---------------------------------------------------------------------------

def test_conditional_binary_non_push():
    # p_cover / (1 - p_push) = 0.4 / 0.8 = 0.5
    p, basis = conditional_binary(0.4, 0.2, 0.4)
    assert p == pytest.approx(0.5)
    assert basis == "CONDITIONAL_NON_PUSH"


def test_conditional_binary_all_push_undefined():
    p, basis = conditional_binary(0.0, 1.0, 0.0)
    assert p is None
    assert basis == "UNDEFINED_ALL_PUSH"


def test_conditional_binary_split_handicap_unavailable():
    p, basis = conditional_binary(0.45, 0.1, 0.45, split_handicap=True)
    assert p is None
    assert basis == "UNAVAILABLE_SPLIT_HANDICAP"


# ---------------------------------------------------------------------------
# Binary Brier / log loss and the doc's reward table (acceptance oracle)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("p,result,expected_brier", [
    (0.55, "COVER", (0.55 - 1) ** 2),   # 0.2025
    (0.55, "LOSS", 0.55 ** 2),          # 0.3025
    (0.5, "COVER", 0.25),
    (0.5, "LOSS", 0.25),
])
def test_brier_binary(p, result, expected_brier):
    assert brier_binary(p, result) == pytest.approx(expected_brier)


def test_brier_binary_rejects_push_result():
    with pytest.raises(ValueError, match="RESULT_INVALID"):
        brier_binary(0.5, "PUSH")


# Doc's illustrative table, binary non-push vs the 50% baseline
# (brier(0.5, y) == 0.25): reward = 0.25 - (p - y)^2.
#   p=0.55: cover 0.25-0.2025=+0.0475, fail 0.25-0.3025=-0.0525
#   p=0.60: +0.0900 / -0.1100
#   p=0.70: +0.1600 / -0.2400
#   p=0.80: +0.2100 / -0.3900
#   p=0.90: +0.2400 / -0.5600
#   p=0.95: +0.2475 / -0.6525
#   p=0.50: 0.0 both ways
@pytest.mark.parametrize("p,cover_reward,loss_reward", [
    (0.55, 0.0475, -0.0525),
    (0.60, 0.0900, -0.1100),
    (0.70, 0.1600, -0.2400),
    (0.80, 0.2100, -0.3900),
    (0.90, 0.2400, -0.5600),
    (0.95, 0.2475, -0.6525),
    (0.50, 0.0, 0.0),
])
def test_doc_reward_table(p, cover_reward, loss_reward):
    assert matched_brier_reward(p, "COVER") == pytest.approx(cover_reward, abs=1e-9)
    assert matched_brier_reward(p, "LOSS") == pytest.approx(loss_reward, abs=1e-9)


def test_log_loss_50_constant():
    assert LOG_LOSS_50 == pytest.approx(0.6931471805599453)
    assert log_loss_binary(0.5, "COVER") == pytest.approx(LOG_LOSS_50)
    assert log_loss_binary(0.5, "LOSS") == pytest.approx(LOG_LOSS_50)


def test_log_loss_binary_clipping():
    # p = 1.0 clips to 1 - eps: -ln(1 - 1e-6) ~= 1e-6, in [0, 1e-5).
    loss = log_loss_binary(1.0, "COVER")
    assert 0.0 <= loss < 1e-5
    assert loss == pytest.approx(-math.log(1.0 - 1e-6))
    # p = 0.0 on the realized outcome clips to eps: -ln(1e-6) ~= 13.8155.
    assert log_loss_binary(0.0, "COVER") == pytest.approx(-math.log(1e-6))
    # Ordinary case: -ln(0.7) on COVER.
    assert log_loss_binary(0.7, "COVER") == pytest.approx(-math.log(0.7))
    assert log_loss_binary(0.7, "LOSS") == pytest.approx(-math.log(0.3))


def test_matched_reward_sign_conventions():
    # benchmark - agent: positive means the agent beat the benchmark.
    assert matched_reward(0.20, 0.25) == pytest.approx(0.05)
    assert matched_reward(0.30, 0.25) == pytest.approx(-0.05)
    assert matched_reward(0.25, 0.25) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# score_claim_probabilities: basis always named
# ---------------------------------------------------------------------------

def test_score_claim_probabilities_cover_result():
    out = score_claim_probabilities(0.4, 0.2, 0.4, "COVER")
    # Unconditional: 0.56 (hand-computed above); conditional p = 0.5,
    # brier = (0.5-1)^2 = 0.25, log_loss = -ln(0.5).
    assert out["unconditional_brier"] == pytest.approx(0.56)
    assert out["unconditional_basis"] == "UNCONDITIONAL_THREE_STATE"
    assert out["conditional"]["p"] == pytest.approx(0.5)
    assert out["conditional"]["basis"] == "CONDITIONAL_NON_PUSH"
    assert out["conditional"]["brier"] == pytest.approx(0.25)
    assert out["conditional"]["log_loss"] == pytest.approx(LOG_LOSS_50)
    assert out["log_loss_benchmark"] == pytest.approx(LOG_LOSS_50)


def test_score_claim_probabilities_settled_push():
    # Unconditional Brier is still defined; the conditional basis is named
    # and the push is explicitly excluded from conditional scoring.
    out = score_claim_probabilities(0.4, 0.2, 0.4, "PUSH")
    assert out["unconditional_brier"] == pytest.approx(0.96)
    assert out["conditional"]["basis"] == "EXCLUDED_REALIZED_PUSH"
    assert out["conditional"]["p"] is None
    assert out["conditional"]["brier"] is None
    assert out["conditional"]["log_loss"] is None


def test_score_claim_probabilities_all_push_and_split():
    out = score_claim_probabilities(0.0, 1.0, 0.0, "COVER")
    assert out["conditional"]["basis"] == "UNDEFINED_ALL_PUSH"
    assert out["conditional"]["p"] is None
    out = score_claim_probabilities(0.45, 0.1, 0.45, "COVER", split_handicap=True)
    assert out["conditional"]["basis"] == "UNAVAILABLE_SPLIT_HANDICAP"
    assert out["conditional"]["brier"] is None


# ---------------------------------------------------------------------------
# distribution_crps (independent of D.score; hand-computed oracles)
# ---------------------------------------------------------------------------

def test_distribution_crps_hand_case():
    # pmf {1: 0.5, 2: 0.5}, y = 1:
    # E|X-y| = 0.5*0 + 0.5*1 = 0.5
    # E|X-X'| = 2 * (0.5*0.5*|1-2|) = 0.5
    # CRPS = 0.5 - 0.25 = 0.25
    assert distribution_crps({1: 0.5, 2: 0.5}, 1) == pytest.approx(0.25)


def test_distribution_crps_symmetric_pmf():
    # Symmetric pmf {-1: 1/3, 0: 1/3, 1: 1/3}, y = 0:
    # E|X-y| = 1/3*1 + 1/3*0 + 1/3*1 = 2/3
    # E|X-X'| = (1/9) * sum over pairs |x-x'| = (1/9) * (1+2+1+1+2+1) = 8/9
    # CRPS = 2/3 - 4/9 = 2/9
    pmf = {-1: 1 / 3, 0: 1 / 3, 1: 1 / 3}
    assert distribution_crps(pmf, 0) == pytest.approx(2 / 9)
    # Degenerate pmf at the observed point: CRPS = 0.
    assert distribution_crps({3: 1.0}, 3) == pytest.approx(0.0)


def test_distribution_crps_zero_mass_observation_stays_finite():
    # Unlike log loss, CRPS does not blow up on a zero-probability outcome.
    crps = distribution_crps({1: 0.5, 2: 0.5}, 7)
    # E|X-7| = 0.5*6 + 0.5*5 = 5.5; CRPS = 5.5 - 0.25 = 5.25
    assert isinstance(crps, float) and math.isfinite(crps)
    assert crps == pytest.approx(5.25)


def test_distribution_crps_matches_reference_implementation():
    # Cross-check against models.common.discrete_research.score (D.score),
    # a second independent implementation, on a small NFL margin distribution.
    from models.common import discrete_research as D
    dist = D.make_distribution([-7, -3, 0, 3, 7], [0.1, 0.25, 0.05, 0.35, 0.25],
                               league="nfl", product="margin",
                               settlement="FULL_GAME_OT_REGULAR",
                               model_id="t", provenance={})
    pmf = dict(zip(dist["support"], dist["masses"]))
    assert distribution_crps(pmf, -3) == pytest.approx(D.score(dist, -3)["crps"])


def test_distribution_crps_rejects_bad_pmf():
    with pytest.raises(ValueError, match="PMF_INVALID"):
        distribution_crps({}, 0)
    with pytest.raises(ValueError, match="PMF_INVALID"):
        distribution_crps({1: 0.5}, 0)  # mass != 1
    with pytest.raises(ValueError, match="PMF_INVALID"):
        distribution_crps({1: 1.5, 2: -0.5}, 0)  # negative mass
    with pytest.raises(ValueError, match="OBSERVED_MARGIN_INVALID"):
        distribution_crps({1: 1.0}, 1.5)


# ---------------------------------------------------------------------------
# weighted_composite: explicit renormalization, never silent
# ---------------------------------------------------------------------------

def test_weighted_composite_full_components():
    components = {"settlement_brier": 0.20, "settlement_log_loss": 0.60,
                  "margin_crps": 4.0, "clv": 0.03}
    out = weighted_composite(components)
    expected = sum(PILOT_WEIGHTS[k] * components[k] for k in PILOT_WEIGHTS)
    assert out["composite"] == pytest.approx(expected)
    assert out["renormalized"] is False
    assert out["missing"] == []
    assert out["used"] == pytest.approx(PILOT_WEIGHTS)
    assert sum(out["used"].values()) == pytest.approx(1.0)


def test_weighted_composite_missing_components_renormalized_with_disclosure():
    components = {"settlement_brier": 0.20, "settlement_log_loss": 0.60,
                  "margin_crps": None, "clv": None}
    out = weighted_composite(components)
    expected = (0.35 * 0.20 + 0.30 * 0.60) / 0.65
    assert out["composite"] == pytest.approx(expected)
    assert out["renormalized"] is True
    assert out["missing"] == ["clv", "margin_crps"]
    assert sum(out["used"].values()) == pytest.approx(1.0)
    assert out["used"]["settlement_brier"] == pytest.approx(0.35 / 0.65)
    assert out["used"]["settlement_log_loss"] == pytest.approx(0.30 / 0.65)


def test_weighted_composite_absent_key_treated_as_missing():
    out = weighted_composite({"clv": 0.03})
    assert out["composite"] == pytest.approx(0.03)
    assert out["renormalized"] is True
    assert out["missing"] == ["margin_crps", "settlement_brier", "settlement_log_loss"]


def test_weighted_composite_custom_weights():
    weights = {"a": 1.0, "b": 3.0}
    out = weighted_composite({"a": 2.0, "b": 0.0}, weights)
    assert out["composite"] == pytest.approx(0.5)
    assert out["used"] == pytest.approx({"a": 0.25, "b": 0.75})


def test_weighted_composite_rejects_unknown_component():
    with pytest.raises(ValueError, match="COMPONENT_UNKNOWN"):
        weighted_composite({"clv": 0.03, "mystery": 1.0})
