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
    for league in ("nba", "nhl", "nfl"):
        other = inputs / f"evidence-{league}-{day}-17-1"
        workflow.write(other / "stage_receipt.json", {"stage": league, "date": day, "run_id": "17",
            "run_attempt": "1", "status": "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", "action_authority": False})
        workflow.write(other / "stage_manifest.json", workflow.manifest(other, "stage_manifest.json"))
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
    (nhl / "stage_receipt.json").unlink()
    (nhl / "stage_manifest.json").unlink()
    workflow.write(nhl / "stage_receipt.json", {
        "stage": "nhl", "date": day, "run_id": "17", "run_attempt": "1",
        "status": "VERIFIED_NATIVE_OUTPUT", "action_authority": False,
        "provider_card_census": {"identity_match": False, "missing_from_native": [
            {"event_id": "NHL:401892859"}]},
    })
    workflow.write(nhl / "stage_manifest.json", workflow.manifest(nhl, "stage_manifest.json"))
    with pytest.raises(ValueError, match="REQUIRED_INPUT_STAGE_INCOMPLETE:nhl"):
        workflow.finalize(day, inputs, output)
    assert not output.exists()
    assert workflow.read(nhl / "stage_receipt.json")["provider_card_census"]["missing_from_native"] == [
        {"event_id": "NHL:401892859"}]


@pytest.mark.parametrize("name", ["simulation-view.html", "simulation-view.json"])
def test_simulation_companion_edit_refused(original_stage, name):
    day, inputs, output = original_stage
    assert workflow.finalize(day, inputs, output) == 2
    (output / name).write_text("[]" if name.endswith(".json") else "VERIFIED")
    with pytest.raises(ValueError, match="DISPLAY_SIMULATION_VIEW_MISMATCH"):
        workflow.verify_aggregate_display(inputs, output, day)


@pytest.mark.parametrize("disclosed", [True, False])
def test_dec5_mls_gap_cannot_disappear_from_matching_board(original_stage, disclosed):
    day, inputs, output = original_stage
    root = inputs / f"evidence-mls-{day}-17-1"
    card = root / "card.json"
    workflow.write(card, {"league":"mls", "card_date":day, "scheduled_game_count":0, "forecasts":[]})
    workflow.write(root / "stage_receipt.json", {
        "stage":"mls","date":day,"run_id":"17","run_attempt":"1",
        "status":"PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT" if disclosed else "VERIFIED_NATIVE_OUTPUT",
        "action_authority":False,"provider_ids":["401937601"],"observed_provider_events":1,
        "card":card.name,"card_sha256":workflow.digest(card),"verified_event_ids":[]})
    workflow.write(root / "stage_manifest.json", workflow.manifest(root,"stage_manifest.json"))
    if not disclosed:
        with pytest.raises(ValueError,match="MLS_PROVIDER_SLATE_UNDISCLOSED.*401937601"):
            workflow.finalize(day, inputs, output)
        assert not output.exists()
        return
    assert workflow.finalize(day, inputs, output)==2
    assert workflow.read(output / "display-verification.json")["sources"]["mls"]["provider_slate"] == {
        "scope":"CAPTURED_PROVIDER_ONLY","identity_match":False,"missing_native_event_ids":["MLS:401937601"],
        "unexpected_native_event_ids":[],"duplicate_native_event_ids":[]}
    assert [r["league"] for r in workflow.read(output / "board.json")]==["cbb"]
    report=workflow.read(output / "report.json")
    report["stage_results"]["mls"]["provider_ids"]=[]
    (output / "report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError,match="DISPLAY_STAGE_RECEIPT_MISMATCH"):
        workflow.verify_aggregate_display(inputs,output,day)


def test_mls_receipt_crosschecks_structured_census_and_signed_ids():
    day="2026-12-05"
    card={"league":"mls","card_date":day,"scheduled_game_count":1,
          "forecasts":[{"event_id":"MLS:401937601","forecast_status":"HELD"}]}
    captured={"401937601":{"event":{"id":"401937601","date":"2026-12-06T00:30Z"},
                           "source_sha256":"f"*64,"retrieved_at_utc":"2026-12-05T12:00Z"}}
    census=workflow.provider_card_census("mls",day,captured,card)
    stage={"date":day,"provider_ids":["401937601"],"status":"PARTIAL_NATIVE_OUTPUT","provider_card_census":census}
    report={"status":"PARTIAL_OR_BLOCKED","failed_stages":["mls"]}
    assert workflow.verify_mls_provider_slate(stage,card,report)["identity_match"]
    # Same row count cannot disguise a substituted or duplicated fixture.
    other=dict(card,forecasts=[{"event_id":"MLS:123"}])
    with pytest.raises(ValueError,match="MLS_PROVIDER_SLATE_RECEIPT_MISMATCH"):
        workflow.verify_mls_provider_slate(stage,other,report)
    with pytest.raises(ValueError,match="MLS_PROVIDER_IDS_UNVERIFIED"):
        workflow.verify_mls_provider_slate({**stage,"provider_ids":None},card,report)
