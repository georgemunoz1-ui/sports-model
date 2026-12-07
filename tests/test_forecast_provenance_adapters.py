"""Read frozen producer outputs; no model execution or issued forecasts."""
import json
from pathlib import Path
import unittest
import zipfile

from scripts import forecast_provenance as provenance

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = {"python": "3.12", "numpy": "2.3.5"}


class ProvenanceAdapters(unittest.TestCase):
    def test_archived_mlb_staged_inputs_preserve_native_serialization_and_reference(self):
        path = ROOT / "docs/releases/2026-09-14-mlb-current/diagnostic_card.json"
        card = json.loads(path.read_bytes())
        row = next(r for r in card["forecasts"] if r["forecast_status"] == "FORECAST_GENERATED")
        record, sources = provenance.fixture(card, row, path.parent, RUNTIME)
        self.assertEqual(record["input_snapshot_hash"], row["input_snapshot_hash"])
        self.assertEqual(record["state"]["engine"], row["diagnostics"]["simulation_model_id"])
        ref = next(s for s in sources if s.get("reference_kind") == "staged_result_bytes")
        self.assertIsNone(ref["observed_utc"])
        self.assertEqual(ref["sha256"], row["provenance"]["source_fetches"][1]["sha256"])
        with self.assertRaisesRegex(ValueError, "INPUT_VECTOR_HASH"):
            provenance.fixture(card, {**row, "input_snapshot_hash": "0" * 64}, path.parent, RUNTIME)

    def test_wnba_manifest_source_is_distinct_from_provider_url(self):
        entry = {"source": "retained current ESPN raw evidence", "fetched_at_utc": "2026-05-10T09:00:00Z", "sha256": "a" * 64}
        cutoff = "2026-05-10T11:00:00Z"
        src = provenance.fetch_source(entry, cutoff, "wnba")
        self.assertEqual(src["reference_kind"], "operational_capture_manifest")
        self.assertIsNone(src["observed_utc"])
        with self.assertRaisesRegex(ValueError, "SOURCE_URL"):
            provenance.fetch_source(entry, cutoff, "nhl")

    def test_archived_december_nfl_fit_and_engine_are_retained(self):
        with zipfile.ZipFile(ROOT / "tests/fixtures/dec07_nfl_verifier.zip") as archive:
            card = json.loads(archive.read("card/diagnostic_card.json"))
        row = card["forecasts"][0]
        record, _ = provenance.fixture(card, row, ROOT, RUNTIME)
        self.assertEqual(record["state"]["fitted_state_sha256"], row["diagnostics"]["model_artifact_sha256"])
        self.assertEqual(record["state"]["engine"], "BERNOULLI_WINNER_DIAGNOSTIC")
        self.assertEqual(record["state"]["season"], 2026)


if __name__ == "__main__":
    unittest.main()
