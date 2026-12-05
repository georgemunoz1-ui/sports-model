import gzip
import json
from pathlib import Path

import numpy as np
import pytest

from scripts.ats_holdout_diagnostics import bootstrap_interval, confidence_bins, diagnose, slope_profile

SOURCE = (Path(__file__).resolve().parents[1] / "data/research/score_recalibration_20261204"
          / "cbb_replay_inputs.json.gz")


def test_frozen_dec4_neutral_comparison_and_clustering():
    r = diagnose(json.loads(gzip.decompress(SOURCE.read_bytes()))["ats_input"])
    assert (r["training_n"], r["n_decisive"], r["n_push"]) == (47, 17, 0)
    neutral = r["arms"]["neutral"]
    assert neutral["brier"] == .25 and neutral["log_loss"] == pytest.approx(np.log(2))
    assert neutral["direction_ties"] == 17
    diff = r["paired_differences"]["challenger_minus_neutral"]
    assert diff["brier"]["mean"] == pytest.approx(.0032500618924306)
    assert diff["log_loss"]["mean"] == pytest.approx(.0064602459897148)
    assert diff["brier"]["iid_game_95"][0] < 0 < diff["brier"]["iid_game_95"][1]
    assert diff["brier"]["game_date_95"] is None
    arm = r["arms"]["challenger"]
    assert [(b["correct"], b["games"]) for b in arm["preferred_side_bins"] if b["games"]] == [(9, 17)]
    assert arm["home_calibration"]["profile_likelihood_95"] == pytest.approx([-8.2640412, 4.5951809])


def test_bins_ties_bounds_and_degenerate_slope():
    p = np.array([.5, .6, .3, 1.])
    y = np.array([0, 0, 0, 1])
    bins, ties = confidence_bins(p, y)
    assert ties == 1
    assert [(b["games"], b["correct"]) for b in bins] == [(0, 0), (1, 0), (1, 1), (0, 0), (1, 1)]
    assert bins[0]["hit_rate_95"] is None and bins[1]["hit_rate_95"][0] == 0 and bins[-1]["hit_rate_95"][1] == 1
    assert slope_profile(np.array([.5, .5]), np.array([0, 1]))["slope"] is None
    assert bootstrap_interval([1., 1., 1.], ["A", "A", "B"]) == [1., 1.]
