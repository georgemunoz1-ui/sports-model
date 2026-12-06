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


@pytest.mark.parametrize("listed_id, missing, unexpected", [
    (None, ["MLS:401937601"], []),
    ("MLS:999", ["MLS:401937601"], ["MLS:999"]),
    ("MLS:401937601", [], []),
])
def test_mls_stage_reconciles_provider_event_with_all_native_rows(
        tmp_path, monkeypatch, listed_id, missing, unexpected):
    day = "2026-12-05"
    kickoff = "2026-12-06T00:30:00Z"
    captured = {"401937601": {"event": {"id": "401937601", "date": kickoff}},
                "998": {"event": {"id": "998", "date": "2026-12-06T20:00:00Z"}}}
    monkeypatch.setattr(workflow, "captured_schedule", lambda *args: ([{"raw_sha256": "a" * 64}], captured))
    monkeypatch.setattr(workflow, "verify_manifest", lambda *args: None)
    monkeypatch.setattr(workflow, "run", lambda *args, **kwargs: 0)
    workflow.write(tmp_path / "packages/mls/package.json", {"model_id": "test.mls"})
    rows = [{"event_id": listed_id, "forecast_status": "HOLD"}] if listed_id else []
    workflow.write(tmp_path / "card/diagnostic_card.json", {
        "league": "mls", "card_date": day, "forecasts": rows, "forecast_count": 0,
        "scheduled_game_count": len(rows), "coverage_breach_event_ids": [r["event_id"] for r in rows],
        "incidents": [], "authority": "SHADOW_ONLY", "actionable": False, "simulation_count": workflow.DRAWS,
        "as_of_utc": "2026-12-05T20:00:00Z", "generated_at_utc": "2026-12-05T20:01:00Z",
        "pit_provenance": {"source_attestation": {"status": "RAW_BYTES_AND_RECEIPTS_VERIFIED"},
                           "pit_status": "TEST_ONLY"},
    })
    stage = workflow.shared("mls", day, tmp_path, tmp_path)
    assert stage["status"] == ("PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT" if missing else "PARTIAL_NATIVE_OUTPUT")
    assert stage["provider_slate"] == {"missing_native_event_ids": missing, "unexpected_native_event_ids": unexpected}
    assert stage["verified_event_ids"] == []


@pytest.mark.parametrize("disclosed", [False, True])
def test_missing_mls_fixture_must_be_disclosed_even_when_exports_match(original_stage, disclosed):
    day, inputs, output = original_stage
    root = inputs / f"evidence-mls-{day}-17-1"
    card = root / "card.json"
    workflow.write(card, {"league": "mls", "forecasts": []})
    workflow.write(root / "stage_receipt.json", {
        "stage": "mls", "date": day, "run_id": "17", "run_attempt": "1",
        "status": "PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT" if disclosed else "VERIFIED_NATIVE_OUTPUT",
        "action_authority": False, "provider_ids": ["401937601"],
        "card": card.name, "card_sha256": workflow.digest(card), "verified_event_ids": [],
    })
    workflow.write(root / "stage_manifest.json", workflow.manifest(root, "stage_manifest.json"))
    if disclosed:
        assert workflow.finalize(day, inputs, output) == 2
        source = workflow.read(output / "display-verification.json")["sources"]["mls"]
        assert source["provider_slate"]["missing_native_event_ids"] == ["MLS:401937601"]
        assert all(row["league"] != "mls" for row in workflow.read(output / "board.json"))
    else:
        with pytest.raises(ValueError, match=r"MLS_PROVIDER_SLATE.*MLS:401937601"):
            workflow.finalize(day, inputs, output)
        assert not output.exists()
