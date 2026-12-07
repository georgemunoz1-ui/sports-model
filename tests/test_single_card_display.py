"""Manual workflow publication must read and verify the actual saved forecast."""

import json
from pathlib import Path

import pytest

from models.common.discrete_research import digest
from scripts.verify_single_card_display import check
from scripts.forecast_provenance import native_prewrite


def sources(tmp_path):
    row = dict(event_id="nba-test", forecast_status="FORECAST_GENERATED",
               home_team="Home", away_team="Away", start_time_utc="2026-12-05T20:00:00Z",
               model_winner="Away", model_p=.55, sim_p=.48, model_id="test.wnba",
               input_snapshot_hash="1"*64, model_state_config_hash="2"*64, simulation={"seed": 4},
               provenance={"source_fetches": [{"source": "https://test.invalid/fixture",
                   "fetched_at_utc": "2026-12-05T13:00:00Z", "sha256": "3"*64}]})
    card = dict(authority="SHADOW_ONLY", actionable=False, card_date="2026-12-05",
                league="WNBA", as_of_utc="2026-12-05T13:01:00Z",
                generated_at_utc="2026-12-05T13:02:00Z", forecasts=[row])
    item = dict(event_id=row["event_id"], home=row["home_team"], away=row["away_team"],
                start=row["start_time_utc"], parent_row_sha256=digest(row), contracts=[], products={})
    review = dict(schema="sports.cross_league_forecast_review.v1", league="wnba",
                  phase="pregame", slate=card["card_date"], action_authority=False,
                  parent_card_sha256=digest(card), rows=[item])
    card_path = tmp_path / "diagnostic_card.json"
    review_path = tmp_path / "forecast_review.json"
    native_prewrite(card, tmp_path)
    for filename, payload in ((card_path, card), (review_path, review)):
        filename.write_text(json.dumps(payload))
    return card_path, review_path


def test_manual_diagnostic_projection_and_source_recheck(tmp_path):
    card, review = sources(tmp_path)
    out = tmp_path / "verified-display"
    result = check(card, review, out)
    assert result["checked_rows"] == 1
    original = (out / "board-summary.md").read_text()
    assert " | No | Away 55.0% | Home 52.0% | " in original
    assert result == check(card, review, out, verify_only=True)
    (out / "board-summary.md").write_text(original.replace("Home 52.0%", "Away 52.0%"))
    with pytest.raises(ValueError, match="Simulation favors"):
        check(card, review, out, verify_only=True)
    (out / "board-summary.md").write_text(original)
    raw = json.loads(review.read_bytes())
    raw["parent_card_sha256"] = "0" * 64
    review.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="FORECAST_REVIEW_PARENT_MISMATCH"):
        check(card, review, out, verify_only=True)


def test_manual_reader_rejects_missing_native_and_changed_publication_provenance(tmp_path):
    card, review = sources(tmp_path)
    out = tmp_path / "display"
    native = card.parent / "forecast-provenance.json"
    original = native.read_bytes()
    native.unlink()
    with pytest.raises(FileNotFoundError):
        check(card, review, out)
    assert not out.exists()
    native.write_bytes(original)
    check(card, review, out)
    (out / "provenance.json").write_text("{}")
    with pytest.raises(ValueError, match="MANUAL_PROVENANCE_READBACK_MISMATCH"):
        check(card, review, out, verify_only=True)


@pytest.mark.parametrize("name", ["diagnostic-shadow-card", "emergency-card"])
def test_manual_workflows_gate_summary_and_card_upload(name):
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows" / (name + ".yml")).read_text()
    steps = workflow.split("      - name: ")
    display = next(step for step in steps if "id: display\n" in step)
    assert "scripts/hosted_card_smoke.py" in display
    assert "steps.smoke_candidate.outcome" in display
    assert any("scripts/verify_single_card_display.py" in s and "id: candidate_ready" in s for s in steps)
    publish = next(step for step in steps if "cat output/card/verified-display/board-summary.md" in step)
    assert "steps.display.outcome == 'success'" in publish
    upload = next(step for step in steps if step.startswith(("Upload diagnostic card artifact", "Upload card artifacts")))
    assert "steps.display.outcome == 'success'" in upload
    failure = next(step for step in steps if step.startswith("Retain source evidence"))
    assert "steps.display.outcome != 'success'" in failure and "diagnostic_card.json" in failure
    assert "board.html" not in failure and ".md" not in failure
