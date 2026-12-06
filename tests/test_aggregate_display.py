"""Read back the published surface from native input files, including partial slates."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import daily_card_workflow as workflow
from scripts import visible_card


@pytest.fixture
def original_stage(tmp_path, monkeypatch):
    day = "2026-12-05"
    for key, value in {"GITHUB_RUN_ID": "17", "GITHUB_RUN_ATTEMPT": "1", "DOWNLOAD_OUTCOME": "success"}.items():
        monkeypatch.setenv(key, value)
    inputs = tmp_path / "inputs"
    stage = inputs / f"evidence-cbb-{day}-17-1"
    source = stage / "card.json"
    workflow.write(source, {"league": "cbb", "forecasts": [{
        "event_id": "test-case", "away_team": "Visitors", "home_team": "Hosts",
        "start_time_utc": "2026-12-05T20:00:00Z", "forecast_status": "FORECAST_GENERATED",
        "p_home_win": .516, "p_home_win_sim": .492, "home_margin": 1.0, "total": 140,
    }]})
    workflow.write(stage / "stage_receipt.json", {"stage": "cbb", "date": day, "run_id": "17",
        "run_attempt": "1", "status": "VERIFIED_NATIVE_OUTPUT", "card": source.name,
        "card_sha256": workflow.digest(source), "verified_event_ids": ["test-case"], "action_authority": False})
    workflow.write(stage / "stage_manifest.json", workflow.manifest(stage, "stage_manifest.json"))
    return day, inputs, tmp_path / "aggregate"


def test_aggregate_verifies_saved_files_and_detects_dropped_stage(original_stage):
    day, inputs, output = original_stage
    assert workflow.finalize(day, inputs, output) == 2
    row, = workflow.read(output / "board.json")
    assert row["model_favorite"] == "Hosts 51.6%"
    assert row["simulation_favorite"] == "Visitors 50.8%"
    assert workflow.verify_aggregate_display(inputs, output, day)["rows"] == 1
    report = workflow.read(output / "report.json")
    del report["stage_results"]["cbb"]["card"]
    (output / "report.json").write_text(json.dumps(report))
    (output / "native/cbb/card.json").unlink()
    with pytest.raises(ValueError, match="DISPLAY_MISSING_ORIGINAL_STAGE"):
        workflow.verify_aggregate_display(inputs, output, day)


def test_corrupt_render_cannot_publish_even_a_partial_card(original_stage):
    day, inputs, output = original_stage
    original_write = visible_card.write_visible_card

    def swap_favorite(folder, *args):
        original_write(folder, *args)
        html = Path(folder) / "board.html"
        html.write_text(html.read_text().replace("Visitors 50.8%", "Hosts 49.2%"))

    with patch.object(visible_card, "write_visible_card", side_effect=swap_favorite):
        with pytest.raises(ValueError, match="Simulation favors"):
            workflow.finalize(day, inputs, output)
    assert not output.exists()


def test_provider_gap_survives_aggregation_without_dropping_other_leagues(original_stage):
    day, inputs, output = original_stage
    nhl = inputs / f"evidence-nhl-{day}-17-1"
    workflow.write(nhl / "stage_receipt.json", {
        "stage": "nhl", "date": day, "run_id": "17", "run_attempt": "1",
        "status": "VERIFIED_NATIVE_OUTPUT", "action_authority": False,
        "provider_card_census": {"identity_match": False, "missing_from_native": [
            {"event_id": "NHL:401892859"}]},
    })
    workflow.write(nhl / "stage_manifest.json", workflow.manifest(nhl, "stage_manifest.json"))
    assert workflow.finalize(day, inputs, output) == 2
    report = workflow.read(output / "report.json")
    assert "nhl" in report["failed_stages"]
    assert report["stage_results"]["nhl"]["provider_card_census"]["missing_from_native"] == [
        {"event_id": "NHL:401892859"}]
    assert [r["event_id"] for r in workflow.read(output / "board.json")] == ["test-case"]


@pytest.mark.parametrize("name", ["simulation-view.html", "simulation-view.json"])
def test_simulation_companion_edit_refused(original_stage, name):
    day, inputs, output = original_stage
    assert workflow.finalize(day, inputs, output) == 2
    (output / name).write_text("[]" if name.endswith(".json") else "VERIFIED")
    with pytest.raises(ValueError, match="DISPLAY_SIMULATION_VIEW_MISMATCH"):
        workflow.verify_aggregate_display(inputs, output, day)
