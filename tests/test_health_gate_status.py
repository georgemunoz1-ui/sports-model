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


def test_refusal_shows_independent_blockers_and_original_diagnostics(tmp_path, capsys):
    log = tmp_path / "health.txt"
    log.write_text('[FAIL] recovery jobs\n[WARN] inputs\n'
                   'REPOSITORY_HEALTH_RED — 1 fail, 1 warn\n'
                   'CURRENT_DATA_SNAPSHOT: {"slate_date": "2026-09-14"}\n'
                   'CURRENT_DATA_READINESS: STALE_SNAPSHOT\n')
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps({"checked_out_sha": "b" * 40, "exit_code": 1}))
    assert main(["--receipt", str(receipt), "--log", str(log), "--expected-sha", SHA]) == 1
    out, err = capsys.readouterr()
    for code in ("HEALTH_EXIT_NONZERO", "HEALTH_CHECKOUT_MISMATCH", "HEALTH_SUMMARY_NOT_FULLY_GREEN",
                 "HEALTH_DATA_READINESS_UNVERIFIED_OR_STALE"):
        assert code in err
    assert all(line in out for line in log.read_text().splitlines())


@pytest.mark.parametrize("value", ["CURRENT?", "CURRENT but stale", "CURRENT\nCURRENT_DATA_READINESS: CURRENT"])
def test_ambiguous_readiness_refused(value):
    with pytest.raises(ValueError, match="HEALTH_DATA_READINESS"):
        enforce(GREEN.replace(": CURRENT", ": " + value), 0)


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
