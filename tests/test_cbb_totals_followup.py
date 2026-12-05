from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from research import cbb_totals_followup as followup


def test_weighted_median_minimizes_paired_average_crps_with_unequal_support_sizes():
    games = [SimpleNamespace(x=np.array([3, 9]), p=np.array([.2, .8]), observed=8),
             SimpleNamespace(x=np.array([2, 4, 12]), p=np.array([.2, .4, .4]), observed=8)]
    shift = followup.integer_shift(games)
    losses = {s: np.mean([followup.crps_integer(g.x+s, g.p, g.observed) for g in games])
              for s in range(-12, 13)}
    assert losses[shift] == min(losses.values())
    assert followup.crps_integer(np.array([2, 5]), np.array([.3, .7]), 8) == pytest.approx(3.27)


def test_archived_diagnostic_matches_original_pit_and_counts_both_tails():
    payload, archive_sha = followup.archived_inputs()
    result = followup.archived_diagnostic(payload, archive_sha)
    base = result["arms"]["baseline"]
    changed = result["arms"]["challenger"]
    assert base["crps"] == pytest.approx(8.82799830706094)
    assert changed["crps"] == pytest.approx(9.012101364053292)
    assert base["central_intervals"][2]["hits"] == 15
    assert changed["central_intervals"][2]["mean_forecast_inclusive_mass"] > .9
    for entry in changed["central_intervals"]:
        assert entry["n"] == entry["hits"] + entry["below"] + entry["above"]
    assert result["slate_clustered_intervals"] is None


def test_model_uses_real_prior_writer_and_rejects_reuse_or_modified_mass(monkeypatch):
    payload, archive_sha = followup.archived_inputs()
    now = datetime(2027, 1, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(followup.D, "writer_clock", lambda: now.isoformat())
    model = followup.freeze(payload, archive_sha)
    assert model["training_n"] == 66
    assert model["shift_points"] == -1
    row = {k: v for k, v in payload["total_evaluation"][0].items() if k not in
           ("observed", "final_status", "result_source_sha256", "result_available_at",
            "result_available_at_utc", "raw_final_status")}
    now += timedelta(hours=1)
    cutoff, start = now - timedelta(minutes=30), now + timedelta(hours=2)
    row.update(event_id="NEW", forecast_cutoff=cutoff.isoformat(),
               forecast_at_utc=(cutoff+timedelta(seconds=2)).isoformat(), start_time_utc=start.isoformat())
    law = followup.predict(model, row)
    assert law["masses"] == row["masses"]
    assert law["support"] == [v-1 for v in row["support"]]
    assert law["artifact_sha256"] == model["artifact_sha256"]
    assert law["action_authority"] is False
    for patch in (dict(masses=list(reversed(row["masses"]))), dict(observed=100), dict(market_input=True),
                  dict(event_id=model["training_events"][0]), dict(forecast_cutoff="2025-01-01T00:00:00Z")):
        with pytest.raises(ValueError):
            followup.predict(model, dict(row, **patch))
    with pytest.raises(ValueError):
        followup.predict(dict(model, shift_points=-9), row)
    now = start
    with pytest.raises(ValueError, match="PREGAME"):
        followup.predict(model, row)
