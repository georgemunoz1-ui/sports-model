"""Offline, deterministic cases; no network, model inference or external sources."""
import json
import pytest
from scripts.health_gate_status import enforce, main

SHA = "a" * 40
GREEN = "REPOSITORY_HEALTH_GREEN — 0 fail, 0 warn\nCURRENT_DATA_READINESS: CURRENT\n"


def test_genuinely_green_passes():
    enforce(GREEN, 0, checked_out_sha=SHA, expected_sha=SHA)


@pytest.mark.parametrize("log, exit_code, error", [
    (GREEN, 1, "HEALTH_EXIT_NONZERO"),
    ("REPOSITORY_HEALTH_RED — 2 fail, 8 warn\nCURRENT_DATA_READINESS: STALE_SNAPSHOT\n", 0, "HEALTH_SUMMARY_NOT_FULLY_GREEN"),
    ("REPOSITORY_HEALTH_GREEN — 0 fail, 1 warn\nCURRENT_DATA_READINESS: CURRENT\n", 0, "HEALTH_SUMMARY_NOT_FULLY_GREEN"),
    ("REPOSITORY_HEALTH_GREEN — 0 fail, 0 warn\nCURRENT_DATA_READINESS: STALE_SNAPSHOT\n", 0, "HEALTH_DATA_READINESS_UNVERIFIED_OR_STALE"),
    ("REPOSITORY_HEALTH_GREEN — 0 fail, 0 warn\nCURRENT_DATA_READINESS: PARTIAL\n", 0, "HEALTH_DATA_READINESS_UNVERIFIED_OR_STALE"),
    ("REPOSITORY_HEALTH_GREEN — 0 fail, 0 warn\nCURRENT_DATA_READINESS: UNACQUIRED\n", 0, "HEALTH_DATA_READINESS_UNVERIFIED_OR_STALE"),
    ("REPOSITORY_HEALTH_GREEN — 0 fail, 0 warn\n", 0, "HEALTH_DATA_READINESS_UNVERIFIED_OR_STALE"),
    (GREEN + "REPOSITORY_HEALTH_GREEN — 0 fail, 0 warn\n", 0, "HEALTH_SUMMARY_NOT_FULLY_GREEN"),
    ("", 0, "HEALTH_SUMMARY_NOT_FULLY_GREEN"),
])
def test_red_or_incomplete_refused(log, exit_code, error):
    with pytest.raises(ValueError, match=error):
        enforce(log, exit_code)


def test_checkout_mismatch_refused():
    with pytest.raises(ValueError, match="HEALTH_CHECKOUT_MISMATCH"):
        enforce(GREEN, 0, checked_out_sha="b" * 40, expected_sha=SHA)


def test_receipt_and_exit_file_modes(tmp_path):
    (tmp_path / "health.txt").write_text(GREEN)
    (tmp_path / "receipt.json").write_text(json.dumps({"checked_out_sha": SHA, "exit_code": 0}))
    (tmp_path / "exit.txt").write_text("0\n")
    assert main(["--receipt", str(tmp_path / "receipt.json"), "--log", str(tmp_path / "health.txt"), "--expected-sha", SHA]) == 0
    assert main(["--exit-code-file", str(tmp_path / "exit.txt"), "--log", str(tmp_path / "health.txt")]) == 0
    (tmp_path / "exit.txt").write_text("1\n")
    assert main(["--exit-code-file", str(tmp_path / "exit.txt"), "--log", str(tmp_path / "health.txt")]) == 1


def test_missing_or_malformed_receipt_refused(tmp_path):
    (tmp_path / "health.txt").write_text(GREEN)
    assert main(["--receipt", str(tmp_path / "missing.json"), "--log", str(tmp_path / "health.txt")]) == 1
    (tmp_path / "receipt.json").write_text(json.dumps({"exit_code": "0"}))
    assert main(["--receipt", str(tmp_path / "receipt.json"), "--log", str(tmp_path / "health.txt")]) == 1
