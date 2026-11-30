"""Contract tests for the ATS claim identity schema; research artifacts only."""
import copy
import json

import pytest

from models.common import discrete_research as D
from ats import identity

FORECAST_SHA = D.digest({"fixture": "synthetic forecast, not a real game"})
QUOTE_SHA = D.digest({"fixture": "synthetic opening quote"})
DIST_SHA = D.digest({"fixture": "synthetic discrete margin distribution"})
KICKOFF = "2026-11-30T17:00:00Z"
CUTOFF = "2026-11-30T12:00:00Z"
LINE_TS = "2026-11-29T20:00:00Z"
COMMITTED = "2026-11-30T12:30:00Z"


def valid_claim():
    """A fresh, fully valid synthetic claim (deliberately non-schema order)."""
    return {
        "claim_type": "ats",
        "schema_version": "ats_claim.v1",
        "authority": {
            "research_only": True,
            "market_overlay": False,
            "official_units": 0.0,
        },
        "identity": {
            "league": "nfl",
            "event_id": "evt-2026-11-30-synthetic",
            "forecast_sha256": FORECAST_SHA,
            "model_version": "v3.2.1",
            "model_id": "margin-net",
            "agent_id": "agent-alpha",
            "claim_id": "claim-0001",
        },
        "timing": {
            "committed_at_utc": COMMITTED,
            "line_timestamp_utc": LINE_TS,
            "information_cutoff_utc": CUTOFF,
            "scheduled_start_utc": KICKOFF,
        },
        "market": {
            "settlement_contract_version": "settle.v2",
            "settlement_period": "FULL_GAME_OT_REGULAR",
            "american_odds": -110,
            "quote_sha256": QUOTE_SHA,
            "quote_id": "quote-open-1",
            "line_source": "book-synthetic",
            "spread_line": -3.5,
            "pick": "home",
        },
        "forecast": {
            "distribution_sha256": DIST_SHA,
            "distribution_id": "dist-synthetic-77",
            "margin_sigma": 13.1,
            "predicted_home_margin": 4.8,
            "p_loss": 0.42,
            "p_push": 0.0,
            "p_cover": 0.58,
        },
        "evaluation": {
            "hypothetical_stake_units": 1.0,
            "benchmark_policy_version": "bench.v1",
            "scoring_policy_version": "score.v1",
            "cohort_id": "cohort-2026-w13",
        },
    }


def expected_canonical():
    """Independent oracle: the normalized claim, written out literally."""
    return {
        "schema_version": "ats_claim.v1",
        "claim_type": "ats",
        "identity": {
            "claim_id": "claim-0001",
            "agent_id": "agent-alpha",
            "model_id": "margin-net",
            "model_version": "v3.2.1",
            "forecast_sha256": FORECAST_SHA,
            "event_id": "evt-2026-11-30-synthetic",
            "league": "nfl",
        },
        "timing": {
            "scheduled_start_utc": "2026-11-30T17:00:00+00:00",
            "information_cutoff_utc": "2026-11-30T12:00:00+00:00",
            "line_timestamp_utc": "2026-11-29T20:00:00+00:00",
            "committed_at_utc": "2026-11-30T12:30:00+00:00",
        },
        "market": {
            "pick": "home",
            "spread_line": -3.5,
            "line_source": "book-synthetic",
            "quote_id": "quote-open-1",
            "quote_sha256": QUOTE_SHA,
            "american_odds": -110.0,
            "settlement_period": "FULL_GAME_OT_REGULAR",
            "settlement_contract_version": "settle.v2",
        },
        "forecast": {
            "p_cover": 0.58,
            "p_push": 0.0,
            "p_loss": 0.42,
            "predicted_home_margin": 4.8,
            "margin_sigma": 13.1,
            "distribution_id": "dist-synthetic-77",
            "distribution_sha256": DIST_SHA,
        },
        "evaluation": {
            "cohort_id": "cohort-2026-w13",
            "scoring_policy_version": "score.v1",
            "benchmark_policy_version": "bench.v1",
            "hypothetical_stake_units": 1.0,
        },
        "authority": {
            "market_overlay": False,
            "research_only": True,
            "official_units": 0.0,
        },
    }


def _reorder(value):
    if isinstance(value, dict):
        return {k: _reorder(v) for k, v in reversed(list(value.items()))}
    return value


def test_valid_claim_validates_seals_and_hashes():
    claim = valid_claim()
    normalized = identity.validate_claim(claim)
    assert normalized == expected_canonical()
    sealed = identity.seal_claim(claim)
    assert sealed["claim_sha256"] == identity.claim_sha256(claim)
    assert sealed["claim_sha256"] == D.digest(expected_canonical())
    sha = sealed["claim_sha256"]
    assert isinstance(sha, str) and len(sha) == 64
    assert int(sha, 16) >= 0  # lowercase 64-hex
    json.dumps(sealed, allow_nan=False)  # JSON-serializable
    # The seal is not part of the hashed content; sealed claims re-validate.
    assert identity.validate_claim(sealed) == normalized
    assert identity.claim_sha256(sealed) == sha


def test_canonical_form_stable_under_insertion_order():
    forward = valid_claim()
    backward = _reorder(valid_claim())
    assert list(forward.keys()) != list(backward.keys())
    assert list(forward["identity"].keys()) != list(backward["identity"].keys())
    assert identity.canonical_claim(forward) == identity.canonical_claim(backward)
    assert identity.claim_sha256(forward) == identity.claim_sha256(backward)


SECTION_FIELDS = [
    ("identity", "claim_id"), ("identity", "agent_id"),
    ("identity", "model_id"), ("identity", "model_version"),
    ("identity", "forecast_sha256"), ("identity", "event_id"),
    ("identity", "league"),
    ("timing", "scheduled_start_utc"), ("timing", "information_cutoff_utc"),
    ("timing", "line_timestamp_utc"), ("timing", "committed_at_utc"),
    ("market", "pick"), ("market", "spread_line"), ("market", "line_source"),
    ("market", "quote_id"), ("market", "quote_sha256"),
    ("market", "american_odds"), ("market", "settlement_period"),
    ("market", "settlement_contract_version"),
    ("forecast", "p_cover"), ("forecast", "p_push"), ("forecast", "p_loss"),
    ("forecast", "predicted_home_margin"), ("forecast", "margin_sigma"),
    ("forecast", "distribution_id"), ("forecast", "distribution_sha256"),
    ("evaluation", "cohort_id"), ("evaluation", "scoring_policy_version"),
    ("evaluation", "benchmark_policy_version"),
    ("evaluation", "hypothetical_stake_units"),
    ("authority", "market_overlay"), ("authority", "research_only"),
    ("authority", "official_units"),
]


@pytest.mark.parametrize("section,field", SECTION_FIELDS)
def test_missing_required_field_raises(section, field):
    claim = valid_claim()
    del claim[section][field]
    with pytest.raises(ValueError, match="ATS_CLAIM_MISSING_FIELD"):
        identity.validate_claim(claim)


@pytest.mark.parametrize("field", ["schema_version", "claim_type"] +
                         sorted(set(s for s, _ in SECTION_FIELDS)))
def test_missing_top_level_field_raises(field):
    claim = valid_claim()
    del claim[field]
    with pytest.raises(ValueError, match="ATS_CLAIM_(MISSING_FIELD|SCHEMA_VERSION|CLAIM_TYPE)"):
        identity.validate_claim(claim)


def test_wrong_schema_version_rejected():
    claim = valid_claim()
    claim["schema_version"] = "ats_claim.v0"
    with pytest.raises(ValueError, match="ATS_CLAIM_SCHEMA_VERSION"):
        identity.validate_claim(claim)


def test_wrong_claim_type_rejected():
    claim = valid_claim()
    claim["claim_type"] = "ml"
    with pytest.raises(ValueError, match="ATS_CLAIM_CLAIM_TYPE"):
        identity.validate_claim(claim)


@pytest.mark.parametrize("p_cover,p_push,p_loss,ok", [
    (0.58, 0.0, 0.42, True),
    (0.5, 0.5, 0.0, True),
    (1.0, 0.0, 0.0, True),
    (0.4, 0.3, 0.4, False),
    (0.3, 0.3, 0.3, False),
])
def test_probability_sum_rule(p_cover, p_push, p_loss, ok):
    claim = valid_claim()
    claim["forecast"]["p_cover"] = p_cover
    claim["forecast"]["p_push"] = p_push
    claim["forecast"]["p_loss"] = p_loss
    if ok:
        normalized = identity.validate_claim(claim)
        assert normalized["forecast"]["p_cover"] == pytest.approx(p_cover)
        assert (normalized["forecast"]["p_cover"] + normalized["forecast"]["p_push"]
                + normalized["forecast"]["p_loss"]) == pytest.approx(1.0)
    else:
        with pytest.raises(ValueError, match="ATS_CLAIM_PROBABILITY_SUM"):
            identity.validate_claim(claim)


@pytest.mark.parametrize("bad", [-0.01, 1.01])
def test_probability_out_of_range_rejected(bad):
    claim = valid_claim()
    claim["forecast"]["p_cover"] = bad
    claim["forecast"]["p_loss"] = 1.0 - bad  # keep the sum at 1.0
    with pytest.raises(ValueError, match="ATS_CLAIM_PROBABILITY"):
        identity.validate_claim(claim)


def test_zero_american_odds_rejected():
    claim = valid_claim()
    claim["market"]["american_odds"] = 0
    with pytest.raises(ValueError, match="ATS_CLAIM_ODDS_ZERO"):
        identity.validate_claim(claim)


@pytest.mark.parametrize("line", [3.25, -2.75, 0.1, 1.75])
def test_spread_line_increment_rule_rejects(line):
    claim = valid_claim()
    claim["market"]["spread_line"] = line
    with pytest.raises(ValueError, match="ATS_CLAIM_SPREAD_INCREMENT"):
        identity.validate_claim(claim)


@pytest.mark.parametrize("line", [-7.0, -3.5, 0.0, 3, 3.5, 10.5])
def test_spread_line_valid_increments_pass(line):
    claim = valid_claim()
    claim["market"]["spread_line"] = line
    assert identity.validate_claim(claim)["market"]["spread_line"] == float(line)


@pytest.mark.parametrize("field", ["scheduled_start_utc", "information_cutoff_utc",
                                   "line_timestamp_utc", "committed_at_utc"])
def test_naive_timestamp_rejected(field):
    claim = valid_claim()
    claim["timing"][field] = "2026-11-30T12:00:00"
    with pytest.raises(ValueError, match="ATS_CLAIM_TIMESTAMP_NAIVE"):
        identity.validate_claim(claim)


@pytest.mark.parametrize("field", list(identity._HASH_FIELDS))
def test_malformed_hash_field_rejected(field):
    claim = valid_claim()
    section = next(s for s in ("identity", "market", "forecast") if field in claim[s])
    claim[section][field] = "not-hex"
    with pytest.raises(ValueError, match="ATS_CLAIM_HASH_INVALID"):
        identity.validate_claim(claim)


def test_tamper_after_seal_changes_hash_but_content_still_validates():
    sealed = identity.seal_claim(valid_claim())
    original_sha = sealed["claim_sha256"]
    tampered = copy.deepcopy(sealed)
    tampered["market"]["line_source"] = "book-tampered"
    # Hash is over canonical content: mutated content hashes differently ...
    assert identity.claim_sha256(tampered) != original_sha
    # ... yet the content itself still satisfies the schema ...
    assert identity.validate_claim(tampered)["market"]["line_source"] == "book-tampered"
    # ... and a resealed copy carries a different seal than the original.
    resealed = identity.seal_claim(tampered)
    assert resealed["claim_sha256"] != original_sha
    assert identity.validate_claim(resealed)


def test_identity_key_contents():
    claim = valid_claim()
    assert identity.identity_key(claim) == (
        "evt-2026-11-30-synthetic", "agent-alpha", "margin-net", "v3.2.1",
        "home", -3.5, "FULL_GAME_OT_REGULAR", "settle.v2")


def test_check_duplicate_rejects_same_identity():
    first = valid_claim()
    second = valid_claim()
    second["identity"]["claim_id"] = "claim-0002"  # distinct id, same identity
    keys = {identity.identity_key(first)}
    with pytest.raises(ValueError, match="ATS_CLAIM_DUPLICATE_IDENTITY"):
        identity.check_duplicate(second, keys)


def test_check_duplicate_allows_same_event_different_model_version():
    first = valid_claim()
    second = valid_claim()
    second["identity"]["model_version"] = "v3.3.0"
    keys = [identity.identity_key(first)]
    identity.check_duplicate(second, keys)  # no raise
    assert identity.identity_key(first) != identity.identity_key(second)


def _quote(observed_at_utc):
    return {"quote_id": "quote-open-1", "observed_at_utc": observed_at_utc}


def test_check_timing_valid_timeline_passes():
    identity.check_timing(valid_claim(),
                          quote=_quote("2026-11-30T12:00:00Z"),
                          quote_expires_at_utc="2026-11-30T16:00:00Z",
                          now_utc="2026-11-30T13:00:00Z")


def test_check_timing_quote_observed_after_commitment_refused():
    with pytest.raises(ValueError, match="ATS_CLAIM_QUOTE_AFTER_COMMITMENT"):
        identity.check_timing(valid_claim(),
                              quote=_quote("2026-11-30T12:30:01Z"),
                              now_utc="2026-11-30T13:00:00Z")


def test_check_timing_quote_observed_at_commitment_allowed():
    # Strict inequality: observation exactly at commitment still follows it.
    identity.check_timing(valid_claim(), quote=_quote(COMMITTED),
                          now_utc="2026-11-30T13:00:00Z")


@pytest.mark.parametrize("committed", [KICKOFF, "2026-11-30T17:00:01Z"])
def test_check_timing_commitment_at_or_after_kickoff_refused(committed):
    claim = valid_claim()
    claim["timing"]["committed_at_utc"] = committed
    claim["timing"]["information_cutoff_utc"] = committed  # keep cutoff <= committed
    with pytest.raises(ValueError, match="ATS_CLAIM_AFTER_KICKOFF"):
        identity.check_timing(claim, now_utc="2026-11-30T18:00:00Z")


def test_check_timing_commitment_at_or_after_quote_expiry_refused():
    with pytest.raises(ValueError, match="ATS_CLAIM_QUOTE_EXPIRED"):
        identity.check_timing(valid_claim(),
                              quote_expires_at_utc=COMMITTED,
                              now_utc="2026-11-30T13:00:00Z")


def test_check_timing_information_cutoff_after_commitment_refused():
    claim = valid_claim()
    claim["timing"]["information_cutoff_utc"] = "2026-11-30T12:30:01Z"
    with pytest.raises(ValueError, match="ATS_CLAIM_CUTOFF_AFTER_COMMITMENT"):
        identity.check_timing(claim, now_utc="2026-11-30T13:00:00Z")


def test_check_timing_naive_now_refused():
    with pytest.raises(ValueError, match="ATS_CLAIM_TIMESTAMP_NAIVE"):
        identity.check_timing(valid_claim(), now_utc="2026-11-30T13:00:00")
