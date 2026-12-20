"""Exercise the same forward persistence boundary called by hosted coverage."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import event_ledger, forward_qualification, hosted
from .test_event_ledger import fixture


class Retention(unittest.TestCase):
    def test_readback_and_refusal(self):
        row, bridge = fixture()
        row.update(disposition="QUARANTINE_12PP", quarantine_gap=bridge, selection_id=None)
        def report(root, diagnostic_rows):
            diagnostic_rows.append(row)
            return dict(errors=[],diagnostic_n_picks=1,tracks={},action_authority=False,
                        publication_eligible=False,market_overlay=False,official_units=0,selection="NO_PICK")
        with tempfile.TemporaryDirectory() as t, patch.object(forward_qualification,"report",report):
            root = Path(t)
            _, receipt = hosted.retain_forward(root,root)
            self.assertEqual(receipt["identified_quarantine"],1)
            [saved] = event_ledger.read_ledger(root/receipt["path"],receipt["sha256"])
            self.assertEqual(saved["snapshot_hash"],row["snapshot_hash"])
            self.assertAlmostEqual(saved["market_brier"],.2704)
            for key,value in [("disposition","SELECT"),("disposition","QUARANTINE_12PP")]:
                row[key] = value
                refused,_ = hosted.retain_forward(root,root)
                self.assertEqual(refused["status"],"INVALID_EVENT_READBACK")
                self.assertNotIn("tracks",refused)
            bridge["shape_pp"] += .5
            refused,_ = hosted.retain_forward(root,root)
            self.assertIn("BRIDGE_MISMATCH",refused["errors"][0])

    def test_missing_ledger(self):
        with tempfile.TemporaryDirectory() as t:
            _, summary = hosted.retain_forward(Path(t),Path(t))
            self.assertIsNone(summary["rows"])
            self.assertEqual(summary["status"],"INVALID_LEDGER")
