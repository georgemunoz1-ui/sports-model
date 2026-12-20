"""The immutable base and subsequent review records must form a single chain."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from scripts import standing_health_triage as triage


class Segments(unittest.TestCase):
    def test_readback_and_denials(self):
        path = triage.ROOT / triage.LEDGER
        original = path.read_bytes()
        third = path.with_suffix("") / "00000003.jsonl"
        with tempfile.TemporaryDirectory() as tmp, patch.object(triage, "ROOT", Path(tmp)):
            local = Path(tmp) / triage.LEDGER
            local.with_suffix("").mkdir(parents=True)
            local.write_bytes(original)
            part = local.with_suffix("") / third.name
            with self.assertRaises(ValueError):
                triage.read_sessions(local)
            part.write_bytes(third.read_bytes())
            sessions = triage.read_sessions(local)
            self.assertEqual(len(sessions), 3)
            self.assertEqual(sessions[-1]["previous_record_sha256"], sessions[-2]["record_sha256"])
            extra = part.with_name("00000005.jsonl")
            extra.write_bytes(part.read_bytes())
            with self.assertRaisesRegex(ValueError, "SEGMENT_ORDER"):
                triage.read_sessions(local)
            extra.unlink()
            part.write_text(json.dumps(dict(sessions[-1], session_id="altered")))
            with self.assertRaisesRegex(ValueError, "CHAIN_INVALID"):
                triage.read_sessions(local)
            self.assertEqual(local.read_bytes(), original)
