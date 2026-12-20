"""The protected prefix and its continuation are a single audit chain."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from scripts import standing_health_triage as triage


class SessionTests(unittest.TestCase):
    def test_continuation_is_required_and_bound_to_old_head(self):
        root = triage.ROOT
        rows = triage.read_sessions(root/triage.LEDGER)
        self.assertIn(triage.FIRST_SUCCESSOR, [r['record_sha256'] for r in rows])
        with TemporaryDirectory() as tmp, patch.object(triage, "ROOT", Path(tmp)):
            prefix = Path(tmp)/triage.LEDGER
            continuation = Path(tmp)/triage.CONTINUATION
            prefix.parent.mkdir(parents=True)
            prefix.write_bytes((root/triage.LEDGER).read_bytes())
            continuation.write_text("")
            with self.assertRaisesRegex(ValueError,"SUCCESSOR_MISSING"):
                triage.read_sessions(prefix)
            continuation.write_bytes((root/triage.CONTINUATION).read_bytes())
            self.assertEqual(triage.read_sessions(prefix), rows)
            prefix.write_text(prefix.read_text().replace("2026-", "2000-", 1))
            with self.assertRaisesRegex(ValueError,"CHAIN_INVALID"):
                triage.read_sessions(prefix)
