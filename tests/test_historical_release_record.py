"""The immutable September release assessment can be reproduced even while release is blocked."""

import json
from pathlib import Path

from harness.release_gate import verify_artifact

EVIDENCE = Path("data/acquisition/2026-09-03_update.json")
MANIFEST = Path("data/releases/2026-09-03_release.json")


def test_september_blocked_release_reproduces_and_altered_decision_is_detected(tmp_path):
    decision, defects = verify_artifact(EVIDENCE, MANIFEST)
    assert decision["global_status"] == "BLOCKED"
    assert not decision["contract_problems"] and not defects
    candidate = json.loads(MANIFEST.read_bytes())
    candidate["global_status"] = "HEALTHY"
    altered = tmp_path / "manifest.json"
    altered.write_text(json.dumps(candidate))
    _, defects = verify_artifact(EVIDENCE, altered)
    assert "GLOBAL_STATUS_MISMATCH" in defects
