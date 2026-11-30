"""Contract tests for ATS quote records and frozen quote lineage."""
import copy

import pytest

from models.common import discrete_research as D
from ats import quotes

EVENT_ID = "evt-2026-11-30-synthetic"


def make_q(quote_id="q-open", observed="2026-11-28T12:00:00Z", odds=-110,
           line=-3.5, expires="2026-11-30T16:00:00Z"):
    return quotes.make_quote(quote_id=quote_id, line_home_convention=line,
                             american_odds=odds, observed_at_utc=observed,
                             source="book-synthetic", league="nfl",
                             event_id=EVENT_ID, expires_at_utc=expires)


def three_quotes():
    opening = make_q("q-open", "2026-11-28T12:00:00Z", odds=-110, line=-3.5)
    decision = make_q("q-decision", "2026-11-29T12:00:00Z", odds=-115, line=-4.0)
    closing = make_q("q-close", "2026-11-30T15:00:00Z", odds=-120, line=-4.5)
    return opening, decision, closing


def test_make_quote_validate_round_trip():
    quote = make_q()
    assert quotes.validate_quote(quote) == quote
    assert quote["schema"] == quotes.QUOTE_SCHEMA == "ats_quote.v1"
    assert isinstance(quote["quote_sha256"], str)
    assert len(quote["quote_sha256"]) == 64
    int(quote["quote_sha256"], 16)


def test_make_quote_digest_matches_independent_content():
    quote = make_q()
    # Independent oracle: the literal normalized record, digested directly.
    expected_content = {
        "schema": "ats_quote.v1",
        "quote_id": "q-open",
        "line_home_convention": -3.5,
        "american_odds": -110.0,
        "observed_at_utc": "2026-11-28T12:00:00+00:00",
        "source": "book-synthetic",
        "league": "nfl",
        "event_id": EVENT_ID,
        "expires_at_utc": "2026-11-30T16:00:00+00:00",
    }
    assert quote["quote_sha256"] == D.digest(expected_content)


def test_make_quote_without_expiry_seals():
    quote = make_q(expires=None)
    assert quote["expires_at_utc"] is None
    assert quotes.validate_quote(quote) == quote


def test_make_quote_zero_odds_rejected():
    with pytest.raises(ValueError, match="ATS_QUOTE_ODDS_ZERO"):
        make_q(odds=0)


def test_make_quote_naive_observed_at_rejected():
    with pytest.raises(ValueError, match="ATS_QUOTE_TIMESTAMP_NAIVE"):
        make_q(observed="2026-11-28T12:00:00")


def test_validate_quote_tampered_odds_rejected():
    quote = make_q()
    quote["american_odds"] = -105.0  # tamper without resealing
    with pytest.raises(ValueError, match="ATS_QUOTE_BINDING_MISMATCH"):
        quotes.validate_quote(quote)


def test_validate_quote_tampered_observation_rejected():
    quote = make_q()
    quote["observed_at_utc"] = "2026-11-27T12:00:00+00:00"
    with pytest.raises(ValueError, match="ATS_QUOTE_BINDING_MISMATCH"):
        quotes.validate_quote(quote)


def test_validate_quote_dropped_seal_rejected():
    quote = make_q()
    del quote["quote_sha256"]
    with pytest.raises(ValueError, match="ATS_QUOTE_BINDING_MISMATCH"):
        quotes.validate_quote(quote)


def test_build_lineage_valid_seals():
    opening, decision, closing = three_quotes()
    lineage = quotes.build_lineage(opening=opening, decision=decision,
                                   closing=closing,
                                   policy_version="quote-policy.v1")
    assert lineage["schema"] == "ats_lineage.v1"
    assert lineage["policy_version"] == "quote-policy.v1"
    assert lineage["opening"] == {"quote_id": "q-open",
                                  "quote_sha256": opening["quote_sha256"]}
    assert lineage["decision"] == {"quote_id": "q-decision",
                                   "quote_sha256": decision["quote_sha256"]}
    assert lineage["closing"] == {"quote_id": "q-close",
                                  "quote_sha256": closing["quote_sha256"]}
    sha = lineage["lineage_sha256"]
    assert isinstance(sha, str) and len(sha) == 64
    int(sha, 16)
    # Independent oracle: literal lineage content digested directly.
    content = dict(lineage)
    content.pop("lineage_sha256")
    assert sha == D.digest(content)


def test_build_lineage_without_closing_seals():
    opening, decision, _ = three_quotes()
    lineage = quotes.build_lineage(opening=opening, decision=decision,
                                   closing=None, policy_version="quote-policy.v1")
    assert lineage["closing"] is None
    assert len(lineage["lineage_sha256"]) == 64


def test_build_lineage_equal_timestamps_allowed():
    opening, _, _ = three_quotes()
    same_time = make_q("q-decision", "2026-11-28T12:00:00Z")
    lineage = quotes.build_lineage(opening=opening, decision=same_time,
                                   closing=None, policy_version="v1")
    assert lineage["decision"]["quote_id"] == "q-decision"


def test_build_lineage_decision_before_opening_rejected():
    opening, _, closing = three_quotes()
    early = make_q("q-early", "2026-11-27T12:00:00Z")
    with pytest.raises(ValueError, match="ATS_LINEAGE_CHRONOLOGY"):
        quotes.build_lineage(opening=opening, decision=early, closing=closing,
                             policy_version="quote-policy.v1")


def test_build_lineage_closing_before_decision_rejected():
    opening, decision, _ = three_quotes()
    late_decision = make_q("q-late", "2026-11-30T16:30:00Z")
    with pytest.raises(ValueError, match="ATS_LINEAGE_CHRONOLOGY"):
        quotes.build_lineage(opening=opening, decision=late_decision,
                             closing=make_q("q-close", "2026-11-30T15:00:00Z"),
                             policy_version="quote-policy.v1")


def test_build_lineage_tampered_quote_rejected():
    opening, decision, closing = three_quotes()
    decision["american_odds"] = -105.0
    with pytest.raises(ValueError, match="ATS_QUOTE_BINDING_MISMATCH"):
        quotes.build_lineage(opening=opening, decision=decision,
                             closing=closing, policy_version="quote-policy.v1")


def test_attach_execution_returns_separate_record_and_preserves_lineage():
    opening, decision, closing = three_quotes()
    lineage = quotes.build_lineage(opening=opening, decision=decision,
                                   closing=closing,
                                   policy_version="quote-policy.v1")
    before = copy.deepcopy(lineage)
    execution_quote = make_q("q-exec", "2026-11-29T12:05:00Z", odds=-108,
                             line=-4.0)
    record = quotes.attach_execution(lineage, execution_quote=execution_quote,
                                     executed_at_utc="2026-11-29T12:06:00Z")
    # The frozen lineage is untouched and carries no execution data.
    assert lineage == before
    assert "execution_sha256" not in lineage
    # The execution record is separate and bound to the lineage digest.
    assert record is not lineage
    assert record["schema"] == "ats_execution.v1"
    assert record["lineage_sha256"] == lineage["lineage_sha256"]
    assert record["execution_quote_id"] == "q-exec"
    assert record["execution_quote_sha256"] == execution_quote["quote_sha256"]
    assert record["price_american_odds"] == -108.0
    assert record["executed_at_utc"] == "2026-11-29T12:06:00+00:00"
    sha = record["execution_sha256"]
    assert isinstance(sha, str) and len(sha) == 64
    int(sha, 16)
    # Independent oracle for the execution digest.
    content = dict(record)
    content.pop("execution_sha256")
    assert sha == D.digest(content)


def test_attach_execution_rejects_tampered_lineage():
    opening, decision, closing = three_quotes()
    lineage = quotes.build_lineage(opening=opening, decision=decision,
                                   closing=closing,
                                   policy_version="quote-policy.v1")
    lineage["policy_version"] = "quote-policy.v2-tampered"
    with pytest.raises(ValueError, match="ATS_LINEAGE_BINDING_MISMATCH"):
        quotes.attach_execution(lineage,
                                execution_quote=make_q("q-exec",
                                                       "2026-11-29T12:05:00Z"),
                                executed_at_utc="2026-11-29T12:06:00Z")


def test_attach_execution_rejects_tampered_execution_quote():
    opening, decision, closing = three_quotes()
    lineage = quotes.build_lineage(opening=opening, decision=decision,
                                   closing=closing,
                                   policy_version="quote-policy.v1")
    bad = make_q("q-exec", "2026-11-29T12:05:00Z")
    bad["american_odds"] = -101.0
    with pytest.raises(ValueError, match="ATS_QUOTE_BINDING_MISMATCH"):
        quotes.attach_execution(lineage, execution_quote=bad,
                                executed_at_utc="2026-11-29T12:06:00Z")


def test_attach_execution_naive_timestamp_rejected():
    opening, decision, _ = three_quotes()
    lineage = quotes.build_lineage(opening=opening, decision=decision,
                                   closing=None, policy_version="v1")
    with pytest.raises(ValueError, match="ATS_QUOTE_TIMESTAMP_NAIVE"):
        quotes.attach_execution(lineage,
                                execution_quote=make_q("q-exec",
                                                       "2026-11-29T12:05:00Z"),
                                executed_at_utc="2026-11-29T12:06:00")
