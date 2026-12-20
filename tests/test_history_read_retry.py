import unittest
from unittest.mock import patch
from scripts.capture_team_histories import capture_history


class Retry(unittest.TestCase):
    def check(self, errors, expected, league="nba"):
        spec = (league, "team_season_schedule", "https://example.invalid", 2)
        responses = [({"status": "FAILED", "error_type": e}, None) for e in errors]
        responses.append(({"status": "CAPTURED"}, {"events": []}))
        with patch("scripts.capture_team_histories.capture", side_effect=responses) as fetch, patch("time.sleep") as sleep:
            row, data = capture_history("out", spec)
        self.assertEqual(fetch.call_count, expected)
        self.assertEqual(sleep.call_count, expected - 1)
        self.assertTrue(all(call.args == ("out", spec) for call in fetch.call_args_list))
        self.assertEqual(len(row.get("prior_failed_reads", [])), expected - 1)
        self.assertEqual(row["status"], "CAPTURED" if expected > len(errors) else "FAILED")
        self.assertEqual(data is None, row["status"] == "FAILED")

    def test_complete(self):
        self.check([], 1)

    def test_interrupted(self):
        self.check(["IncompleteRead"], 2)
        self.check(["ConnectionResetError", "TimeoutError"], 3)

    def test_exhausted(self):
        self.check(["IncompleteRead"] * 3, 3)

    def test_no_retry(self):
        for e in ["ValueError", "HTTPError", "JSONDecodeError"]:
            self.check([e], 1)
        self.check(["IncompleteRead"], 1, "nhl")
