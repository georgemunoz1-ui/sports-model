"""Tests for ats.weights -- product-specific ensemble weights."""

import math

import pytest

from ats.weights import (
    WEIGHTS_POLICY,
    chronological_folds,
    matched_population,
    product_weights,
    selection_layer_overlay,
)


def _records(n, *, start_day=1):
    return [
        {"event_id": f"e{i:02d}", "committed_at_utc": f"2026-01-{start_day + i:02d}T00:00:00Z"}
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# chronological_folds
# ---------------------------------------------------------------------------
def test_chronological_folds_blocked_and_strictly_earlier():
    records = _records(12)
    folds = chronological_folds(records, n_folds=3)
    assert len(folds) == 3
    prev_test_end = -1
    for train, test in folds:
        assert train and test
        # test block is contiguous in the committed_at_utc ordering
        test_ts = [r["committed_at_utc"] for r in test]
        assert test_ts == sorted(test_ts)
        # every train record is strictly earlier than every test record
        assert max(r["committed_at_utc"] for r in train) < min(test_ts)
        # expanding window: train ends where the previous test block ended
        assert len(train) > prev_test_end
        prev_test_end = len(train)


def test_chronological_folds_sorts_input_by_timestamp():
    records = _records(12)
    shuffled = list(reversed(records))
    assert chronological_folds(shuffled, n_folds=3) == chronological_folds(records, n_folds=3)


def test_chronological_folds_missing_timestamp_raises():
    records = _records(5)
    del records[3]["committed_at_utc"]
    with pytest.raises(ValueError, match="ATS_WEIGHTS_NO_TIMESTAMP"):
        chronological_folds(records, n_folds=2)


def test_chronological_folds_too_few_records_returns_fewer_valid_folds():
    # 2 records, 3 folds: blocks starve; only folds with non-empty train AND
    # test survive (documented skip), never an empty-train fold.
    folds = chronological_folds(_records(2), n_folds=3)
    assert all(train and test for train, test in folds)
    assert len(folds) < 3


# ---------------------------------------------------------------------------
# matched_population
# ---------------------------------------------------------------------------
def test_matched_population_inner_join():
    recs = {
        "a": [{"event_id": "e1"}, {"event_id": "e2"}, {"event_id": "e3"}],
        "b": [{"event_id": "e2"}, {"event_id": "e3"}, {"event_id": "e4"}],
        "c": [{"event_id": "e3"}, {"event_id": "e2"}],
    }
    out = matched_population(recs)
    for agent in ("a", "b", "c"):
        assert sorted(r["event_id"] for r in out[agent]) == ["e2", "e3"]


def test_matched_population_non_overlapping_agent_empties_intersection():
    # Strict inner join: an agent sharing no events with the rest empties the
    # common intersection, so every agent maps to an empty list -- a lone
    # fixture-picker destroys comparability for the whole cohort.
    recs = {
        "a": [{"event_id": "e1"}],
        "b": [{"event_id": "e1"}, {"event_id": "e9"}],
        "loner": [{"event_id": "x1"}, {"event_id": "x2"}],
    }
    out = matched_population(recs)
    assert out["loner"] == []
    assert out["a"] == []
    assert out["b"] == []


def test_matched_population_missing_event_id_raises():
    with pytest.raises(ValueError, match="ATS_WEIGHTS_NO_EVENT_ID"):
        matched_population({"a": [{"event_id": "e1"}, {"no_id": 1}]})


# ---------------------------------------------------------------------------
# product_weights
# ---------------------------------------------------------------------------
def test_product_weights_softmax_negative_loss():
    losses = {
        "sharp": {"ats": 0.20, "moneyline": 0.20, "totals": 0.20},
        "dull": {"ats": 0.25, "moneyline": 0.25, "totals": 0.25},
    }
    out = product_weights(losses)
    for product in ("ats", "moneyline", "totals"):
        w = out[product]
        e_sharp, e_dull = math.exp(-0.20), math.exp(-0.25)
        assert w["sharp"] == pytest.approx(e_sharp / (e_sharp + e_dull))
        assert w["dull"] == pytest.approx(e_dull / (e_sharp + e_dull))
        assert sum(w.values()) == pytest.approx(1.0)
        assert w["sharp"] > w["dull"]
    assert out["policy"] == WEIGHTS_POLICY == "SOFTMAX_NEG_LOSS_CHRONOLOGICAL_MATCHED"
    assert "separate selection layer" in out["note"]


def test_product_weights_none_loss_excludes_that_product_only():
    losses = {
        "sharp": {"ats": 0.20, "moneyline": 0.20},
        "dull": {"ats": 0.25, "moneyline": None},
    }
    out = product_weights(losses)
    assert set(out["ats"]) == {"sharp", "dull"}
    assert out["moneyline"] == {"sharp": pytest.approx(1.0)}
    assert out["excluded"]["dull"]["moneyline"] == "LOSS_UNAVAILABLE"
    # excluded from that product only -- not from "ats"
    assert "ats" not in out["excluded"]["dull"]


def test_product_weights_low_coverage_excluded_with_reason():
    losses = {"sharp": {"ats": 0.20}, "lazy": {"ats": 0.19}}
    coverage = {"sharp": 0.97, "lazy": 0.50}
    out = product_weights(losses, min_coverage=0.90, coverage_by_agent=coverage)
    assert out["ats"] == {"sharp": pytest.approx(1.0)}
    assert "COVERAGE_BELOW_MIN" in out["excluded"]["lazy"]["ats"]


def test_product_weights_unknown_coverage_excluded_when_registry_given():
    losses = {"sharp": {"ats": 0.20}, "ghost": {"ats": 0.19}}
    out = product_weights(losses, coverage_by_agent={"sharp": 0.95})
    assert out["ats"] == {"sharp": pytest.approx(1.0)}
    assert out["excluded"]["ghost"]["ats"] == "COVERAGE_UNKNOWN"


def test_product_weights_per_product_sums_to_one_among_included():
    losses = {
        "a": {"ats": 0.22, "moneyline": 0.21},
        "b": {"ats": 0.23, "moneyline": 0.19},
        "c": {"ats": None, "moneyline": 0.24},
    }
    out = product_weights(losses)
    for product in ("ats", "moneyline"):
        assert sum(out[product].values()) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# selection_layer_overlay
# ---------------------------------------------------------------------------
def test_selection_layer_overlay_shift_capped():
    native = {"a": 0.5, "b": 0.3, "c": 0.2}
    perf = {"a": 0.20, "b": 0.0, "c": -0.20}  # symmetric outliers
    out = selection_layer_overlay(native, perf, max_shift=0.10)
    adjusted = out["weights"]
    for agent in native:
        assert abs(adjusted[agent] - native[agent]) <= 0.10 + 1e-12
    # extreme performance moves are capped: max_shift binds exactly
    assert adjusted["c"] == pytest.approx(native["c"] - 0.10)
    assert adjusted["a"] == pytest.approx(native["a"] + 0.10)
    assert adjusted["b"] == pytest.approx(native["b"])
    assert out["overlay_applied"] is True
    assert out["max_shift"] == pytest.approx(0.10)
    assert sum(adjusted.values()) == pytest.approx(1.0)


def test_selection_layer_overlay_does_not_mutate_input():
    native = {"a": 0.6, "b": 0.4}
    snapshot = dict(native)
    selection_layer_overlay(native, {"a": 0.03, "b": -0.03})
    assert native == snapshot


def test_selection_layer_overlay_missing_performance_gets_zero_shift():
    native = {"a": 0.5, "b": 0.5}
    out = selection_layer_overlay(native, {"a": 0.02})
    assert out["weights"]["b"] == pytest.approx(native["b"])
