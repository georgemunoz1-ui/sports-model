#!/usr/bin/env python3
"""ATS earn-or-die acceptance checklist (design doc section 11).

Each test names its checklist item. These are integration-level: they exercise
the real module gates, not mocks. Fixtures are synthetic with declared
provenance; authority is OFF everywhere (research_only, official_units 0.0).
"""

import pytest

from ats import identity, settlement, scoring, clv, gates, pipeline
from ats import quotes as quotes_mod
from models.common import discrete_research as D

KICKOFF = "2026-12-06T18:00:00+00:00"


def _claim(**over):
    claim = {
        "schema_version": "ats_claim.v1",
        "claim_type": "ats",
        "identity": {
            "claim_id": "ATS-20261206-TEST-001",
            "agent_id": "agent-contextual-efficiency",
            "model_id": "nfl-contextual",
            "model_version": "1.4.2",
            "forecast_sha256": D.digest({"fixture": "forecast"}),
            "event_id": "nfl:2026:4015478",
            "league": "NFL",
        },
        "timing": {
            "scheduled_start_utc": KICKOFF,
            "information_cutoff_utc": "2026-12-06T17:00:00+00:00",
            "line_timestamp_utc": "2026-12-06T17:05:00+00:00",
            "committed_at_utc": "2026-12-06T17:10:00+00:00",
        },
        "market": {
            "pick": "away",
            "spread_line": 3.5,
            "line_source": "synthetic_test_book",
            "quote_id": "Q-TEST-001",
            "quote_sha256": D.digest({"fixture": "quote"}),
            "american_odds": -110,
            "settlement_period": "FULL_GAME",
            "settlement_contract_version": "ats_settlement.v1",
        },
        "forecast": {
            "p_cover": 0.58,
            "p_push": 0.00,
            "p_loss": 0.42,
            "predicted_home_margin": 2.1,
            "margin_sigma": 13.0,
            "distribution_id": "dist-test-001",
            "distribution_sha256": D.digest({"fixture": "distribution"}),
        },
        "evaluation": {
            "cohort_id": "cohort-pilot-2026",
            "scoring_policy_version": "ats_scoring.v1",
            "benchmark_policy_version": "ats_benchmark.v1",
            "hypothetical_stake_units": 1.0,
        },
        "authority": {"market_overlay": False, "research_only": True, "official_units": 0.0},
    }
    # deep-merge overrides
    for key, val in over.items():
        if isinstance(val, dict) and isinstance(claim.get(key), dict):
            claim[key].update(val)
        else:
            claim[key] = val
    return claim


def _quote(**over):
    base = {
        "quote_id": "Q-TEST-001",
        "line_home_convention": -3.5,
        "american_odds": -110,
        "observed_at_utc": "2026-12-06T17:05:00+00:00",
        "source": "synthetic_test_book",
        "league": "NFL",
        "event_id": "nfl:2026:4015478",
        "expires_at_utc": "2026-12-06T17:55:00+00:00",
    }
    base.update(over)
    return quotes_mod.make_quote(**base)


def _score(home, away, **over):
    rec = {"event_id": "nfl:2026:4015478", "home_score": home, "away_score": away,
           "status": "CLOSED", "terminal_verified": True,
           "source": "espn_scoreboard_api"}
    rec.update(over)
    return rec


# --- Checklist items 1-5: settlement orientation and push handling ----------

def test_item01_home_minus3_wins_by_exactly3_pushes():
    # Home -3 (home pick, spread_line=-3) wins 27-24 => A = 3 + (-3) = 0
    assert settlement.settle(27, 24, pick="home", spread_line=-3.0) == "PUSH"


def test_item02_away_plus3point5_loses_by3_covers():
    # Away +3.5 loses 24-21 => M=3, A = -3 + 3.5 = +0.5
    assert settlement.settle(24, 21, pick="away", spread_line=3.5) == "COVER"


def test_item03_away_plus2point5_loses_by3_loses():
    assert settlement.settle(24, 21, pick="away", spread_line=2.5) == "LOSS"


def test_item04_home_plus3_loses_by3_pushes():
    # Home +3 loses 21-24 => M=-3, A = -3 + 3 = 0
    assert settlement.settle(21, 24, pick="home", spread_line=3.0) == "PUSH"


@pytest.mark.parametrize("spread,pick", [(0.5, "home"), (0.5, "away"), (-7.5, "home"),
                                         (13.5, "away"), (-2.5, "away"), (6.5, "home")])
def test_item05_half_point_line_on_integer_scores_never_pushes(spread, pick):
    for home in range(0, 41, 7):
        for away in range(0, 41, 6):
            assert settlement.settle(home, away, pick=pick, spread_line=spread) != "PUSH"


# --- Checklist item 6: unconditional vs conditional Brier --------------------

def test_item06_unconditional_vs_conditional_brier_verified():
    # Historical defect (docs/MARGIN_INTEGRATION_20261021.md): scoring
    # unconditional probabilities on push-excluded survivors. Verify both
    # bases independently: p=(0.4, 0.2, 0.4), realized COVER.
    p_c, p_p, p_l = 0.4, 0.2, 0.4
    uncond = scoring.brier_three(p_c, p_p, p_l, "COVER")
    assert uncond == pytest.approx((0.4 - 1) ** 2 + 0.2 ** 2 + 0.4 ** 2)  # 0.36
    p_cond, basis = scoring.conditional_binary(p_c, p_p, p_l)
    assert basis == "CONDITIONAL_NON_PUSH"
    assert p_cond == pytest.approx(0.5)
    cond = scoring.brier_binary(p_cond, "COVER")
    assert cond == pytest.approx(0.25)
    # The two bases must never be numerically confused: 0.36 != 0.25.
    assert uncond != pytest.approx(cond)


# --- Checklist items 7-9: claim admission REFUSE gates -----------------------

def test_item07_quote_timestamp_after_commitment_refuses():
    quote = _quote(observed_at_utc="2026-12-06T17:20:00+00:00")  # after 17:10 commit
    claim = _claim()
    out = pipeline.adjudicate_claim(claim=claim, quote=quote,
                                    score_record=_score(24, 21),
                                    now_utc="2026-12-06T21:00:00+00:00")
    assert out["status"] == "REFUSED"
    assert out["disposition"] == "ATS_CLAIM_QUOTE_AFTER_COMMITMENT"


def test_item08_claim_committed_after_kickoff_refuses():
    claim = _claim(timing={"committed_at_utc": "2026-12-06T18:05:00+00:00"})
    out = pipeline.adjudicate_claim(claim=claim,
                                    quote=_quote(expires_at_utc=None),
                                    score_record=_score(24, 21),
                                    now_utc="2026-12-06T21:00:00+00:00")
    assert out["status"] == "REFUSED"
    assert out["disposition"] == "ATS_CLAIM_AFTER_KICKOFF"


def test_item09_duplicate_event_model_contract_identity_refuses():
    claim = _claim()
    keys = {identity.identity_key(claim)}
    with pytest.raises(ValueError) as exc:
        identity.check_duplicate(_claim(), keys)
    assert "ATS_CLAIM_DUPLICATE_IDENTITY" in str(exc.value)
    # Same event, different model version: NOT a duplicate.
    identity.check_duplicate(_claim(identity={"model_version": "1.4.3"}), keys)


# --- Checklist item 10: unverified final score never settles ------------------

def test_item10_unverified_final_score_stays_pending():
    claim = _claim()
    for bad in [_score(24, 21, status="IN_PROGRESS"),
                _score(24, 21, terminal_verified=False),
                None]:
        out = pipeline.adjudicate_claim(claim=claim, quote=_quote(), score_record=bad,
                                        now_utc="2026-12-06T21:00:00+00:00")
        assert out["status"] == "PENDING"
        assert out["disposition"] == "UNVERIFIED_FINAL_SCORE"
        assert out["settlement"] is None and out["scoring"] is None


# --- Checklist item 11: cross-line CLV requires comparable price --------------

def test_item11_different_closing_handicap_without_comparable_price_unavailable():
    # Entry +3.5 at -110; closing main line moved to +2.5 with no alternative
    # quote at +3.5 => CLV_UNAVAILABLE, never a cross-contract price compare.
    out = clv.cross_line_price_clv(entry_handicap=3.5, entry_american_odds=-110,
                                   closing_quotes={2.5: -120})
    assert out["basis"] == "CLV_UNAVAILABLE"
    assert out["price_clv"] is None
    # Comparable contract available => price CLV computed.
    ok = clv.cross_line_price_clv(entry_handicap=3.5, entry_american_odds=-110,
                                  closing_quotes={3.5: -120})
    assert ok["basis"] == "COMPARABLE_CONTRACT"
    assert ok["price_clv"] > 0  # -110 beats the -120 close


# --- Checklist item 12: retired agents continue research-only ----------------

def test_item12_retired_agent_continues_research_only():
    cont = gates.research_only_continuation("RETIRED")
    assert cont["research_only"] is True
    assert cont["shadow_execution"] is True
    q = gates.research_only_continuation("QUARANTINED")
    assert q["research_only"] is True
    assert q.get("official_units") == 0.0  # official claim submission barred
    # And a full retirement decision requires demonstrated OUT-OF-SAMPLE
    # underperformance — in-sample numbers never retire an agent.
    retired = gates.evaluate_survival(
        agent_id="agent-a", current_state="ACTIVE",
        summary={"n": 600, "mean_brier": 0.31, "out_of_sample": True},
        integrity_flags=[], criteria=None, now_utc="2026-12-06T21:00:00+00:00",
        policy_version="ats_gates.v1")
    assert retired["to_state"] == "RETIRED"
    not_retired = gates.evaluate_survival(
        agent_id="agent-a", current_state="ACTIVE",
        summary={"n": 600, "mean_brier": 0.31, "out_of_sample": False},
        integrity_flags=[], criteria=None, now_utc="2026-12-06T21:00:00+00:00",
        policy_version="ats_gates.v1")
    assert not_retired["to_state"] != "RETIRED"


# --- End-to-end: a valid claim settles fully ----------------------------------

def test_end_to_end_valid_claim_settles_and_seals(tmp_path):
    ledger_path = tmp_path / "ledger.jsonl"
    claim = _claim()
    quote = _quote()
    out = pipeline.adjudicate_claim(
        claim=claim, quote=quote, score_record=_score(24, 21),
        closing_quotes={3.5: -120}, margin_pmf={3: 0.0891, 4: 0.0396, 5: 0.05, 2: 0.05, 6: 0.7713},
        ledger_path=str(ledger_path), now_utc="2026-12-06T21:00:00+00:00")
    assert out["status"] == "SETTLED"
    assert out["settlement"]["result"] == "COVER"          # away +3.5, lost by 3
    assert out["settlement"]["paper_roi_units"] == pytest.approx(10.0 / 11.0)
    assert out["scoring"]["unconditional_brier"] == pytest.approx((0.58 - 1) ** 2 + 0.42 ** 2)
    assert out["clv"]["basis"] == "COMPARABLE_CONTRACT"
    rec = out["ledger"]
    assert rec["record_sha256"]  # sealed
    text = ledger_path.read_text().strip().splitlines()
    assert len(text) == 1
    # ledger verifies clean
    from ats import ledger as ledger_mod
    assert ledger_mod.verify_ledger(str(ledger_path))["corrupt"] == []
