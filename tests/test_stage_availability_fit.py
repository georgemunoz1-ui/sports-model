"""Synthetic tests of staging only. Never install fixtures into the registry."""
import json
import pytest
from test_pro_availability import specimen
from scripts.stage_availability_fit import A, stage


@pytest.mark.parametrize("league", ["nba", "nhl"])
def test_stage_only_reproducible_archives(tmp_path, league):
    archive = tmp_path / "archive"
    history = [specimen(tmp_path, league, i, train=True) for i in range(16)]
    model = A.fit(tmp_path, history, league, "2025-04-01T10:00:00Z")
    A.retain_training_history(tmp_path, archive, history)
    pin = A.put(archive, model)["sha256"]
    output = tmp_path / "proposal"
    other = "nba" if league == "nhl" else "nhl"
    with pytest.raises(ValueError, match="FIT_LEAGUE"):
        stage(archive, other, pin, output)
    altered = A.put(archive, dict(model, action_authority=True))["sha256"]
    with pytest.raises(ValueError, match="FIT_REPLAY_MISMATCH"):
        stage(archive, league, altered, output)
    assert not output.exists()
    status = stage(archive, league, pin, output)
    assert status["enrolled"] is False and not status["action_authority"]
    directory = output / "data/model_selection"
    registry = json.loads((directory / "availability_research_fits.json").read_bytes())
    assert registry == {**A.ENROLLED_FITS, league: [*A.ENROLLED_FITS[league], pin]}
    assert json.loads((directory / "availability_fits" / (pin + ".json")).read_bytes()) == model
    with pytest.raises(FileExistsError):
        stage(archive, league, pin, output)
    (archive / "training-history.json").write_text("[]")
    with pytest.raises(ValueError, match="FIT_HISTORY"):
        stage(archive, league, pin, tmp_path / "invalid")
    assert not (tmp_path / "invalid").exists()
