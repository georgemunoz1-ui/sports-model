"""Exact-line grading, fitting isolation, and research-only holdout gates."""
import copy
import json
import subprocess
import sys

import numpy as np
import pytest

from research.ats_calibration import _apply, apply_ats, evaluate_ats


CUTOFF = "2026-12-04T18:00:00Z"


def row(eid, day, *, line=-3., margin=4, probabilities=(.3, .1, .6), status="official"):
    return {
        "market_input": False, "probability_source": "EXACT_LINE_MARGIN_DISTRIBUTION",
        "sport": "CBB", "cohort": "HOSTED", "model_id": "frozen-margin", "settlement": "FULL_GAME_OT",
        "event_id": eid, "forecast_sha256": "a" * 64, "line_source_sha256": "b" * 64,
        "result_source_sha256": "c" * 64, "forecast_at_utc": f"2026-12-{day:02d}T19:00:00Z",
        "line_captured_at_utc": f"2026-12-{day:02d}T19:15:00Z",
        "start_time_utc": f"2026-12-{day:02d}T20:00:00Z",
        "result_available_at_utc": f"2026-12-{day:02d}T23:00:00Z",
        "actual_home_margin": margin, "home_spread": line, "p_home_loss": probabilities[0],
        "p_push": probabilities[1], "p_home_win": probabilities[2], "final_status": status,
    }


def test_home_signed_lines_exact_push_and_split():
    rows = [row("h1", 3, margin=2), row("h2", 3),
            row("a", 4, margin=3), row("b", 4, line=1.5, margin=-1, probabilities=(.4, 0, .6)),
            row("c", 4, line=1.5, margin=-2, probabilities=(.4, 0, .6)),
            row("community", 4, status="community_reported")]
    result = evaluate_ats(rows, cutoff=CUTOFF)
    group = result["reports"][0]
    assert (group["training_n"], group["holdout_n"], group["raw"]["n_decisive"]) == (2, 3, 2)
    assert group["exclusions"] == {"community_reported": 1}
    assert [r["home_outcome"] for r in group["holdout_quotes"]] == ["push", "win", "loss"]
    assert group["holdout_quotes"][0]["p_push"] > 0
    assert group["holdout_quotes"][1]["p_push"] == 0
    assert group["status"] == "HOLD" and result["action_authority"] is False
    assert group["raw"]["brier_decisive"] == pytest.approx((.6**2 + .4**2) / 2)
    flipped = copy.deepcopy(rows)
    flipped[2]["actual_home_margin"] = 6
    again = evaluate_ats(flipped, cutoff=CUTOFF)["reports"][0]
    assert again["temperature_slope"] == group["temperature_slope"]
    assert again["fit_input_sha256"] == group["fit_input_sha256"]
    assert again["holdout_input_sha256"] != group["holdout_input_sha256"]


@pytest.mark.parametrize(("change", "error"), [
    ({"line_captured_at_utc": "2026-12-04T21:15:00Z"}, "CHRONOLOGY"),
    ({"home_spread": .5}, "PROBABILITIES"),
    ({"actual_home_margin": 4.5}, "MARGIN"),
    ({"forecast_sha256": ""}, "SHA256"),
    ({"home_spread": .25}, "HALF_LINE"),
    ({"p_home_win": .8}, "PROBABILITIES"),
])
def test_invalid_rows_fail_closed(change, error):
    with pytest.raises(ValueError, match=error):
        evaluate_ats([{**row("a", 4), **change}], cutoff=CUTOFF)


def test_cohort_separation_late_result_and_duplicate():
    delayed = {**row("a", 3), "result_available_at_utc": "2026-12-04T19:00:00Z"}
    rows = [delayed, row("b", 3), row("c", 4), {**row("c", 4), "cohort": "LOCAL"}]
    hosted, local = evaluate_ats(rows, cutoff=CUTOFF)["reports"]
    assert hosted["training_n"] == 1 and hosted["exclusions"]["embargo"] == 1
    assert local["training_n"] == 0 and local["reasons"] == ["MISSING_TRAIN_OR_HOLDOUT"]
    with pytest.raises(ValueError, match="DUPLICATE"):
        evaluate_ats(rows + [row("b", 4)], cutoff=CUTOFF)


def test_support_symmetric_and_monotone():
    p = np.array([[.7, .1, .2], [.6, .1, .3], [.4, 0., .6], [0., 1., 0.]])
    q = _apply(p, .4)
    np.testing.assert_allclose(q.sum(axis=1), 1.)
    np.testing.assert_allclose(_apply(p[:, ::-1], .4), q[:, ::-1])
    assert np.all(np.diff(q[:3, 2]) > 0) and q[2, 1] == 0 and q[3, 1] == 1


def test_missing_support_diagnostic_and_cli(tmp_path):
    rows = [row("c", 3, line=-3, margin=3, probabilities=(.4, 0, .6)), row("d", 4)]
    req, dest = tmp_path / "req.json", tmp_path / "report.json"
    req.write_text(json.dumps({"rows": rows, "cutoff": CUTOFF}))
    subprocess.run([sys.executable, "scripts/cross_sport_distribution_research.py",
                    "evaluate-ats", "--input", str(req), "--output", str(dest)], check=True)
    group = json.loads(dest.read_text())["reports"][0]
    assert group["status"] == "HOLD" and group["reasons"] == ["TRAINING_OUTCOME_HAS_ZERO_SUPPORT"]


def test_fit_and_apply_without_final_or_holdout():
    fit = evaluate_ats([row("train", 3)], cutoff=CUTOFF)["reports"][0]
    model = fit["calibrator"]
    future = row("future", 4)
    for k in ("actual_home_margin", "result_source_sha256", "result_available_at_utc", "final_status"):
        future.pop(k)
    out = apply_ats([future], model=model)
    assert out["quotes"][0]["event_id"] == "future" and not out["action_authority"]
    with pytest.raises(ValueError, match="REUSED"):
        apply_ats([{**future, "event_id": "train"}], model=model)
    with pytest.raises(ValueError, match="SCOPE"):
        apply_ats([{**future, "cohort": "LOCAL"}], model=model)
    with pytest.raises(ValueError, match="CALIBRATOR"):
        apply_ats([future], model={**model, "temperature_slope": .123})
    with pytest.raises(ValueError, match="BLIND"):
        apply_ats([{**future, "market_input": True}], model=model)


def test_diagnostic_final_never_passes_official_and_sparse_bin_unassessed():
    rows = [row("train", 3), row("official", 4), row("diagnostic", 4, status="diagnostic")]
    group = evaluate_ats(rows, cutoff=CUTOFF)["reports"][0]
    assert group["final_status_counts"]["holdout"] == {"official": 1, "diagnostic": 1}
    assert group["gates"]["official_finals"] is False
    assert group["gates"]["overconfidence_within_10pp"] is None
    assert group["day_clustered_decisive_brier_delta"]["interval_95"] is None
    rows.append(row("later", 5, margin=2))
    ci = evaluate_ats(rows, cutoff=CUTOFF)["reports"][0]["day_clustered_decisive_brier_delta"]
    assert ci["n_game_days"] == 2 and len(ci["interval_95"]) == 2


def test_pmf_reprices_the_actual_line_and_rejects_stale_quotes():
    train = row("train", 3)
    law = {"support": [2, 3, 4], "masses": [.3, .1, .6]}
    train["margin_pmf"] = law
    holdout = {**row("holdout", 4, line=-2), "margin_pmf": law}
    with pytest.raises(ValueError, match="MISMATCH"):
        evaluate_ats([train, holdout], cutoff=CUTOFF)
    for field in ("p_home_loss", "p_push", "p_home_win"):
        holdout.pop(field)
    group = evaluate_ats([train, holdout], cutoff=CUTOFF)["reports"][0]
    assert group["raw"]["mean_p_push"] == pytest.approx(.3)
    assert group["raw"]["log_loss_three_way"] == pytest.approx(-np.log(.7))


def test_actual_writer_clock_separate_from_numerical_procedure(monkeypatch):
    from research import ats_calibration
    monkeypatch.setattr(ats_calibration, "writer_clock", lambda: "2026-12-05T00:00:00Z")
    first = evaluate_ats([row("train", 3), row("test", 4)], cutoff=CUTOFF)["reports"][0]
    assert first["holdout_quotes"][0]["calibrator_existed_at_forecast_cutoff"] is False
    out = apply_ats([row("test", 4)], model=first["calibrator"])
    assert out["quotes"][0]["calibrator_existed_at_forecast_cutoff"] is False
    monkeypatch.setattr(ats_calibration, "writer_clock", lambda: "2026-12-06T01:00:00Z")
    second = evaluate_ats([row("train", 3), row("test", 4)], cutoff=CUTOFF)["reports"][0]
    assert first["calibrator"]["procedure_sha256"] == second["calibrator"]["procedure_sha256"]
    assert first["calibrator"]["artifact_sha256"] != second["calibrator"]["artifact_sha256"]
