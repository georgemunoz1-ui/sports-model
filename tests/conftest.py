import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def pytest_terminal_summary(terminalreporter):
    """Always identify skipped cases even when CI runs pytest -q."""
    for report in terminalreporter.stats.get("skipped", []):
        terminalreporter.write_line(f"SKIP_EVIDENCE {report.nodeid} {report.longrepr}")
