"""Recovery handoff metadata checks. No model execution or forecast writing."""
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "scripts/daily_nfl_recovery.py"
spec = importlib.util.spec_from_file_location("_recovery_scope_subject", path)
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


class WinnerBoundaryTests(unittest.TestCase):
    def setUp(self):
        unavailable = {"status": "UNAVAILABLE_FOR_SELECTED_ARM", "reason": "FROZEN_JOINT_RESIDUAL_POOL_IS_COMBINED_SPECIFIC"}
        self.row = {"event_id":"fixture","forecast_status":"FORECAST_GENERATED","model_id":recovery.MODEL_ID,
                    "input_snapshot_hash":"input","model_state_config_hash":"fit","simulation":{"joint_scores":unavailable},
                    "projected_total":None,"projected_home_points":None,"projected_away_points":None,
                    "total_market":"UNSUPPORTED_BY_TIER","diagnostics":{"model_id":recovery.MODEL_ID,"selected_arm":"qb",
                    "score_simulation":unavailable,"joint_distribution":None,"prediction":{"total_points":42.0}}}
        self.card = {"league":"NFL","forecasts":[self.row]}

    def receipt(self):
        raw = json.dumps(self.row, sort_keys=True, separators=(",",":")).encode()
        ref = {k:self.row[k] for k in ("event_id","model_id","model_state_config_hash","input_snapshot_hash")}
        ref["display_row_sha256"] = hashlib.sha256(raw).hexdigest()
        return {"inference_traces":[ref]}

    def test_winner_only_receipt_preserves_internal_diagnostic(self):
        recovery.verify_recovered_winner_scope(self.card, self.receipt())

    def test_rehashed_winner_receipt_cannot_introduce_numeric_total(self):
        self.row["projected_total"] = 42
        with self.assertRaisesRegex(ValueError, "BINARY_WINNER_ONLY"):
            recovery.verify_recovered_winner_scope(self.card, self.receipt())

    def test_joint_distribution_cannot_hide_behind_null_total(self):
        self.row["diagnostics"]["joint_distribution"] = {"mean_total":42}
        with self.assertRaisesRegex(ValueError, "BINARY_WINNER_ONLY"):
            recovery.verify_recovered_winner_scope(self.card, self.receipt())

    def test_changed_row_cannot_reuse_winner_receipt(self):
        receipt = self.receipt()
        self.row["input_snapshot_hash"] = "other"
        with self.assertRaisesRegex(ValueError, "RECEIPT_BINDING"):
            recovery.verify_recovered_winner_scope(self.card, receipt)
