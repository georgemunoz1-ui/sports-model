"""Check original NFL inputs and negative controls without running a fit or a draw."""
from copy import deepcopy
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts import forecast_provenance as provenance
from scripts.card_admission import AdmissionError
from scripts.visible_card import write_visible_card


def archived_card():
    with ZipFile(Path(__file__).parent / "fixtures/dec07_nfl_verifier.zip") as archive:
        return json.loads(archive.read("card/diagnostic_card.json"))


def test_archived_state_identity_separates_runtime_from_original_hash(tmp_path):
    card = archived_card()
    producer = provenance.execution()
    initial = provenance.evidence(card, tmp_path, producer)
    record = initial["fixtures"][0]
    assert record["event_id"] == "2026_13_DAL_SEA"
    row = card["forecasts"][0]
    names = row["diagnostics"]["arm_feature_references"]["arms"]["qb"]["feature_names"]
    assert len(names) == 23 and len(row["model_input_snapshot"]) == 100
    assert record["input_snapshot_hash"] == provenance.fingerprint(row["model_input_snapshot"])
    assert record["numeric_feature_vector_sha256"] == provenance.fingerprint({name: row["model_input_snapshot"][name] for name in names})
    assert record["numeric_feature_vector_sha256"] != record["input_snapshot_hash"]
    assert set(record["source_ids"]) == set(initial["sources"])
    assert all(s["observed_utc"] is None for s in initial["sources"].values())
    other_runtime = deepcopy(producer)
    other_runtime["runtime"]["numpy"] = "different-build"
    replay = provenance.evidence(card, tmp_path, other_runtime)["fixtures"][0]
    assert replay["state"]["archived_model_state_config_hash"] == record["state"]["archived_model_state_config_hash"]
    assert replay["state_and_runtime_sha256"] != record["state_and_runtime_sha256"]
    assert provenance.evidence(card, tmp_path, producer) == initial


def test_native_refusal_preserves_multiple_independent_gate_failures(tmp_path):
    card = archived_card()
    row = card["forecasts"][0]
    card["coverage_breach_event_ids"] = ["unissued-fixture"]
    row.setdefault("grading", {})["home_won"] = True
    row["model_input_snapshot"]["intercept_corruption"] = 1
    with pytest.raises(AdmissionError) as refusal:
        provenance.native_prewrite(card, tmp_path)
    report = json.loads((tmp_path / "admission-refusal.json").read_bytes())
    assert report["failures"] == refusal.value.findings
    pairs = {(e["gate"], e["event_id"]) for e in report["failures"]}
    assert {("coverage", "unissued-fixture"), ("display", row["event_id"]), ("provenance", row["event_id"])} <= pairs
    assert list(tmp_path.iterdir()) == [tmp_path / "admission-refusal.json"]


@pytest.mark.parametrize("fetched,observed", [("2026-12-07T13:01Z", None),
                                              ("2026-12-07T12:00Z", "2026-12-07T12:30Z"),
                                              ("2026-12-07T12:00", None)])
def test_source_clock_rejects_future_and_ambiguous_times(fetched, observed):
    with pytest.raises(AdmissionError):
        provenance.source("https://fixture.invalid/report", fetched, "a"*64, "2026-12-07T13:00Z", observed)


def test_missing_provenance_blocks_first_display_write(tmp_path):
    with pytest.raises(AdmissionError, match="PUBLICATION_PROVENANCE_MISSING"):
        write_visible_card(tmp_path, "2026-12-07", "review", [], [])
    assert not list(tmp_path.iterdir())
