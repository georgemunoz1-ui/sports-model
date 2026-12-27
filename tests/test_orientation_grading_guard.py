import pytest
from core.orientation_grading_guard import (
    GuardViolationError,
    VerifiedEvidence,
    append_grade,
    canonical_sha256,
    evaluate_certification_eligibility,
    verify_forecast_seal,
    verify_price_and_orientation,
)

APPROVED_MODELS = {"nfl.elo_mc.v1_certified"}


def _make_receipt(**overrides):
    r = {
        "event_id": "2026_16_CIN_IND",
        "home_team": "IND",
        "away_team": "CIN",
        "home_line": 9.5,
        "away_line": -9.5,
        "home_price": -105,
        "away_price": -115,
        "authenticated_provenance": True,
        "home_ml": 410, "away_ml": -550,
        "lane": "FORWARD_LIVE",
    }
    r.update(overrides)
    r["receipt_sha256"] = canonical_sha256(r, exclude_keys=("receipt_sha256",))
    return r


def _make_forecast(**overrides):
    f = {
        "event_id": "2026_16_CIN_IND",
        "model_id": "nfl.elo_mc.v1_certified",
        "config_sha256": "c" * 64,
        "prospective_registration_id": "REG-20261226-001",
        "sealed_utc": "2026-12-26T20:46:00Z",
        "kickoff_utc": "2026-12-26T21:30:00Z",
        "seed": 1856010471,
        "draw_digest_sha256": "d" * 64,
        "lane": "FORWARD_LIVE",
    }
    f.update(overrides)
    f["forecast_sha256"] = canonical_sha256(f, exclude_keys=("forecast_sha256",))
    return f


# --- 8 Required Adversarial Tests ---

def test_1_correct_spread_with_swapped_juice_rejected():
    receipt = _make_receipt()
    quote = {
        "event_id": "2026_16_CIN_IND",
        "home_team": "IND",
        "away_team": "CIN",
        "home_line": 9.5,
        "away_line": -9.5,
        "home_price": -115,  # swapped (matches the bug caught in nfl_week16_experiment JSON)
        "away_price": -105,
    }
    with pytest.raises(GuardViolationError, match="PRICE_SOURCE_BINDING_MISMATCH"):
        verify_price_and_orientation(quote, receipt)


def test_2_quote_copied_from_another_event_rejected():
    receipt = _make_receipt(event_id="2026_16_CIN_IND")
    quote = {
        "event_id": "2026_16_WAS_MIN",
        "home_team": "IND",
        "away_team": "CIN",
        "home_line": 9.5,
        "away_line": -9.5,
        "home_price": -105,
        "away_price": -115,
    }
    with pytest.raises(GuardViolationError, match="PRICE_SOURCE_BINDING_MISMATCH"):
        verify_price_and_orientation(quote, receipt)


def test_3_modified_odds_after_sealing_rejected():
    receipt = _make_receipt()
    receipt["home_price"] = -110  # tampered without recomputing receipt_sha256
    quote = {k: receipt[k] for k in ("event_id", "home_team", "away_team", "home_line", "away_line", "home_price", "away_price")}
    with pytest.raises(GuardViolationError, match="SOURCE_HASH_MISMATCH"):
        verify_price_and_orientation(quote, receipt)


def test_4_training_receipt_sealed_before_kickoff_rejected():
    receipt = _make_receipt(lane="TRAINING_ONLY")
    forecast = _make_forecast()
    settlement = {"settled_utc": "2026-12-27T01:05:00Z"}
    with pytest.raises(GuardViolationError, match="TRAINING_ONLY_EXCLUDED"):
        evaluate_certification_eligibility(forecast, receipt, settlement, APPROVED_MODELS)


def test_5_unregistered_pregame_research_forecast_remains_uncertified():
    receipt = _make_receipt()
    forecast = _make_forecast(
        prospective_registration_id=None,
        artifact_label="EXPERIMENT_ONLY_not_a_pick",
    )
    settlement = {"settled_utc": "2026-12-27T01:05:00Z"}
    eligible, reasons = evaluate_certification_eligibility(forecast, receipt, settlement, APPROVED_MODELS)
    assert eligible is False
    assert "UNREGISTERED_FORECAST" in reasons
    assert "RESEARCH_EXPERIMENT_ONLY" in reasons


def test_6_changed_simulation_seed_or_draw_digest_rejected():
    forecast = _make_forecast(seed=999999999)
    with pytest.raises(GuardViolationError, match="SIM_SEED_MISMATCH"):
        verify_forecast_seal(forecast, expected_seed=1856010471, expected_draw_digest="d" * 64)

    forecast2 = _make_forecast(draw_digest_sha256="tampered_digest")
    with pytest.raises(GuardViolationError, match="SIM_DIGEST_MISMATCH"):
        verify_forecast_seal(forecast2, expected_seed=1856010471, expected_draw_digest="d" * 64)


def test_7_settlement_timestamp_preceding_kickoff_rejected():
    grade = {"event_id": "2026_16_CIN_IND", "market": "spread", "outcome": "AWAY_COVER", "settled_utc": "2026-12-26T21:00:00Z"}
    with pytest.raises(GuardViolationError, match="SETTLEMENT_PRECEDES_KICKOFF"):
        append_grade([], grade, kickoff_utc="2026-12-26T21:30:00Z")


def test_8_duplicate_grade_with_conflicting_outcome_rejected():
    g1 = {"event_id": "2026_16_CIN_IND", "market": "spread", "outcome": "AWAY_COVER", "settled_utc": "2026-12-27T01:05:00Z"}
    g2 = {"event_id": "2026_16_CIN_IND", "market": "spread", "outcome": "HOME_COVER", "settled_utc": "2026-12-27T01:10:00Z"}
    ledger = append_grade([], g1, kickoff_utc="2026-12-26T21:30:00Z")
    with pytest.raises(GuardViolationError, match="DUPLICATE_GRADE_CONFLICT"):
        append_grade(ledger, g2, kickoff_utc="2026-12-26T21:30:00Z")


# Synthetic examples from screenshot quotes

def test_synthetic_was_min_valid_binding():
    receipt = _make_receipt(
        event_id="2026_16_WAS_MIN",
        home_team="MIN",
        home_ml=-340, away_ml=275,
        away_team="WAS",
        home_line=-7.0,
        away_line=7.0,
        home_price=-108,
        away_price=-112,
    )
    quote = {k: receipt[k] for k in ("event_id", "home_team", "away_team", "home_line", "away_line", "home_price", "away_price")}
    verify_price_and_orientation(quote, receipt)


def packet():
    r = _make_receipt(book="FanDuel", market="spread", captured_utc="2026-12-26T21:00:00Z")
    f = _make_forecast(home_team="IND", away_team="CIN")
    s = dict(event_id=f["event_id"], status="FINAL", lane="FORWARD_LIVE",
             settled_utc="2026-12-27T01:05:00Z", home=23, away=41)
    pins = VerifiedEvidence("2026-12-26T20:47:00Z", f["prospective_registration_id"],
                            f["model_id"], f["config_sha256"], f["forecast_sha256"],
                            r["receipt_sha256"], f["seed"], f["draw_digest_sha256"],
                            canonical_sha256(s))
    return f, r, s, pins


def test_independent_pins_required():
    f, r, s, pins = packet()
    verify_price_and_orientation(dict(r), r)
    assert evaluate_certification_eligibility(f, r, s, APPROVED_MODELS) == (
        False, ["EXTERNAL_EVIDENCE_REQUIRED", "QUOTE_REQUIRED"])
    assert evaluate_certification_eligibility(f, r, s, APPROVED_MODELS, evidence=pins, quote=dict(r)) == (True, [])


@pytest.mark.parametrize("index,key,value,reason", [
    (1, "event_id", "other", "EVENT_MISMATCH"),
    (2, "event_id", "other", "EVENT_MISMATCH"),
    (0, "lane", "RESEARCH", "RESEARCH_EXPERIMENT_ONLY"),
    (1, "authenticated_provenance", "false", "UNAUTHENTICATED_PROVENANCE"),
    (0, "certified_forward_eligible", False, "RESEARCH_EXPERIMENT_ONLY"),
    (2, "status", "LIVE", "FINAL_REQUIRED"),
    (1, "lane", None, "RESEARCH_EXPERIMENT_ONLY"),
])
def test_noncertifying_inputs(index, key, value, reason):
    f, r, s, pins = packet()
    (f, r, s)[index][key] = value
    ok, reasons = evaluate_certification_eligibility(f, r, s, APPROVED_MODELS, evidence=pins, quote=dict(r))
    assert not ok and reason in reasons


@pytest.mark.parametrize("index,key,value,code", [
    (0, "config_sha256", "b"*64, "REGISTRATION_MISMATCH"),
    (0, "seed", 42, "SIM_SEED_MISMATCH"),
    (0, "sealed_utc", "2026-12-26T20:45:00Z", "FORECAST_PIN_MISMATCH"),
    (1, "home_price", -115, "SOURCE_PIN_MISMATCH"),
    (2, "home", 99, "SETTLEMENT_PIN_MISMATCH"),
])
def test_rehash_cannot_replace_pins(index, key, value, code):
    f, r, s, pins = packet()
    (f, r, s)[index][key] = value
    for row, field in [(f, "forecast_sha256"), (r, "receipt_sha256")]:
        row[field] = canonical_sha256(row, (field,))
    with pytest.raises(GuardViolationError, match=code):
        evaluate_certification_eligibility(f, r, s, APPROVED_MODELS, evidence=pins, quote=dict(r))


@pytest.mark.parametrize("change,code", [
    (dict(home_line=-9.5, away_line=9.5), "SPREAD_ML_ORIENTATION_MISMATCH"),
    (dict(home_line=8.5), "SPREAD_NOT_MIRRORED"),
    (dict(home_ml=-110, away_ml=-110), "PICKEM_LINE_REQUIRED"),
    (dict(home_team="CIN"), "INVALID_EVENT"),
    (dict(home_price=True), "INVALID_PRICE"),
    (dict(home_line=float("nan")), "INVALID_PAYLOAD"),
])
def test_bad_board(change, code):
    with pytest.raises(GuardViolationError, match=code):
        r = _make_receipt(**change)
        verify_price_and_orientation(dict(r), r)


def test_empty_board():
    r = dict(home_line=0, away_line=0)
    r["receipt_sha256"] = canonical_sha256(r)
    with pytest.raises(GuardViolationError, match="PRICE_SOURCE_BINDING_MISMATCH"):
        verify_price_and_orientation(dict(r), r)


def test_copy_replay_and_same_outcome_conflict():
    f, _, s, _ = packet()
    g = dict(s, outcome="AWAY_COVER", market="spread", meta={"price": -105})
    ledger = append_grade([], g, f["kickoff_utc"])
    assert append_grade(ledger, g, f["kickoff_utc"]) == ledger
    g["meta"]["price"] = -115
    assert ledger[0]["meta"]["price"] == -105
    with pytest.raises(GuardViolationError, match="DUPLICATE_GRADE_CONFLICT"):
        append_grade(ledger, g, f["kickoff_utc"])


@pytest.mark.parametrize("stamp,code", [
    ("2026-12-26T21:30:00", "NAIVE_TIMESTAMP"),
    ("bad", "TIMESTAMP_PARSE"),
    ("2026-12-26T13:30:00-08:00", "SETTLEMENT_PRECEDES_KICKOFF"),
])
def test_clocks(stamp, code):
    with pytest.raises(GuardViolationError, match=code):
        append_grade([], dict(settled_utc=stamp), "2026-12-26T21:30:00Z")


def test_eligibility_cannot_ignore_swapped_quote():
    f, r, s, pins = packet()
    q = dict(r, home_price=-115, away_price=-105)
    with pytest.raises(GuardViolationError, match="PRICE_SOURCE_BINDING_MISMATCH"):
        evaluate_certification_eligibility(f, r, s, APPROVED_MODELS, evidence=pins, quote=q)
