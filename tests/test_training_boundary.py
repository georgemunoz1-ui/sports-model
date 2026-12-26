"""Exercise the real prospective writers. No live artifacts, network or registration."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import canonical_forecasts as shared, canonical_cbb as cbb
from scripts import register_daily_card as daily, register_mlb_calibration as mlb
from scripts import training_boundary as boundary


class TrainingBoundaryTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.registry = self.root / "registry"
        self.path = self.root / "card.json"
        self.payload = {"events": [{"event_id": "NBA:42", "points": 102}]}
        self.receipt = boundary.make_training_receipt(self.payload)

    def refuse_shared(self, path, reason="TRAINING"):
        with self.assertRaisesRegex(ValueError, reason):
            shared.register(path, self.registry, 1, {})
        self.assertFalse(self.registry.exists())

    def test_domain_bound_digest_and_detached_payload(self):
        body = {k: v for k, v in self.receipt.items() if k != "sha256"}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(hashlib.sha256(canonical).hexdigest(), self.receipt["sha256"])
        self.assertEqual("TRAINING_ONLY", self.receipt["lane"])
        self.payload["events"].clear()
        observed = boundary.verify_training_receipt(self.receipt)
        observed["events"].clear()
        self.assertEqual(len(boundary.verify_training_receipt(self.receipt)["events"]), 1)

    def test_training_path_blocked_before_read_by_actual_writers(self):
        path = self.root / "data/training/2026/pregame.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"league":"NBA"}')
        with patch.object(Path, "open", side_effect=AssertionError("read before rejection")):
            self.refuse_shared(path)
            with self.assertRaisesRegex(ValueError, "TRAINING"):
                shared.verified_artifact(path, 1, 1)
            with self.assertRaisesRegex(ValueError, "TRAINING"):
                cbb.register(path, {}, {}, self.registry)
            with self.assertRaisesRegex(ValueError, "TRAINING"):
                mlb.register(path, self.registry / "registry.json", 1, {})
            with self.assertRaisesRegex(ValueError, "TRAINING"):
                daily.validate_stage(path.parent, "nba", {})

    def test_moved_marked_file_blocked_independent_of_path(self):
        self.path.write_text(json.dumps(self.receipt))
        self.refuse_shared(self.path)
        with self.assertRaisesRegex(ValueError, "TRAINING"):
            cbb.register(self.path, {}, {}, self.registry)
        with self.assertRaisesRegex(ValueError, "TRAINING"):
            mlb.register(self.path, self.registry / "registry.json", 1, {})

    def test_nested_citation_and_artifact_and_readback(self):
        for card in ({"pit_provenance": {"source_fetches": [self.receipt]}},
                     {"diagnostics": {"receipt": {"label": "TRAINING_ONLY"}}},
                     {"raw": [{"file": "data%2Ftraining%2Fcapture.json"}]}):
            self.path.write_text(json.dumps(card))
            self.refuse_shared(self.path)
        with self.assertRaisesRegex(ValueError, "TRAINING"):
            shared.verify_receipt(self.registry, {"evidence": self.receipt})
        with self.assertRaisesRegex(ValueError, "TRAINING"):
            shared.register(self.path, self.registry, 1, {"evidence": self.receipt})

    def test_rebadging_and_body_tampering(self):
        for change in ({"lane": "FORWARD"}, {"sha256": "a"*64}, {"payload": {"event": 7}},
                       {"lane": "FORWARD", "schema": "sports.forward.v1"}):
            altered = {**self.receipt, **change}
            with self.assertRaisesRegex(ValueError, "TRAINING"):
                boundary.verify_training_receipt(altered)
            self.path.write_text(json.dumps({"receipt": altered}))
            self.refuse_shared(self.path)

    def test_traversal_and_symlink_aliases(self):
        data = self.root / "data/training"
        data.mkdir(parents=True)
        (data / "input.json").write_text("{}")
        self.refuse_shared(self.root / "data/not-training/../training/input.json", "TRAVERSAL|TRAINING")
        (self.root / "alias").symlink_to(data, target_is_directory=True)
        self.refuse_shared(self.root / "alias/input.json", "SYMLINK|TRAINING")
        self.path.symlink_to(data / "input.json")
        self.refuse_shared(self.path, "SYMLINK|TRAINING")

    def test_renamed_receipt_and_sidecar(self):
        source = self.root / "renamed.bin"
        source.write_text(json.dumps(self.receipt))
        self.path.write_text(json.dumps({"evidence": {"receipt_path": source.name}}))
        self.refuse_shared(self.path)
        self.path.write_text("{}")
        self.path.with_suffix(".receipt.json").write_text(json.dumps(self.receipt))
        self.refuse_shared(self.path)

    def test_independent_product_registration_cannot_bypass_daily(self):
        from scripts import canonical_market_contracts as contracts, nfl_product_registry as nfl
        stage = self.root / "stage"
        stage.mkdir()
        (stage / "capture.json").write_text(json.dumps(self.receipt))
        with self.assertRaisesRegex(ValueError, "TRAINING"):
            contracts.enroll(stage / "card.json", stage, {}, {}, self.registry)
        with self.assertRaisesRegex(ValueError, "TRAINING"):
            nfl.enroll(stage, {}, {}, {}, self.registry)
        self.assertFalse(self.registry.exists())

    def test_cited_data_with_separate_receipt_and_unwrapped_capture(self):
        (self.root / "source.json").write_text("{}")
        (self.root / "source.receipt").write_text(json.dumps(self.receipt))
        self.path.write_text(json.dumps({"source_path": "source.json"}))
        self.refuse_shared(self.path)
        for schema in ("nba-training-v1", "training.scoreboards.v1"):
            self.path.write_text(json.dumps({"source": {"schema": schema}}))
            self.refuse_shared(self.path)

    def test_legacy_mlb_writer_rejects_before_ledger_access(self):
        from harness import forecast_registry as registry
        self.path.write_text(json.dumps(self.receipt))
        with patch.object(registry, "_load", side_effect=AssertionError("unexpected ledger access")):
            for path in (self.path, self.root / "data/training/card.json"):
                with self.assertRaisesRegex(ValueError, "TRAINING"):
                    registry.append_forecast({"artifact_ref": {"path": str(path)}})

    def test_duplicate_labels_do_not_override_training_marker(self):
        self.path.write_text('{"lane":"TRAINING_ONLY","lane":"FORWARD"}')
        self.refuse_shared(self.path, "DUPLICATE_JSON_KEY")

    def test_stage_rejects_training_before_manifest_hash(self):
        stage = self.root / "stage"
        stage.mkdir()
        (stage / "stage_receipt.json").write_text(json.dumps({"nested": self.receipt}))
        with patch.object(daily.daily, "digest", side_effect=AssertionError("unexpected digest")):
            with self.assertRaisesRegex(ValueError, "TRAINING"):
                daily.validate_stage(stage, "nba", {})

    def test_legacy_source_unmarked_continues_to_existing_pit_gate(self):
        card = {"league": "CFB", "pit_provenance": {"pit_status": "PIT_UNKNOWN"}}
        self.path.write_text(json.dumps(card))
        self.assertEqual(boundary.forward_json(self.path), card)
        with self.assertRaisesRegex(ValueError, "SOURCE_CHRONOLOGY_UNVERIFIED"):
            shared.register(self.path, self.registry, 1, {})
        self.assertFalse((self.registry / "registry.json").exists())


if __name__ == "__main__":
    unittest.main()
