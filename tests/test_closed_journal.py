import os
from pathlib import Path

from harness.journal_continuity import closed_root_intact


def test_checkout_order_is_irrelevant_but_even_an_undated_append_is_detected(tmp_path):
    original = (Path(__file__).resolve().parents[1] / "progress.md").read_bytes()
    redirect = tmp_path / "progress.md"
    redirect.write_bytes(original)
    os.utime(redirect, (2_000_000_000, 2_000_000_000))
    assert closed_root_intact(tmp_path)
    redirect.write_bytes(original + b"undated handoff\n")
    os.utime(redirect, (1, 1))
    assert not closed_root_intact(tmp_path)
