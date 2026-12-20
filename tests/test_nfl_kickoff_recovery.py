"""No inference. Test the repair against the Dec 20 failure shape."""
import datetime as dt
import unittest

from scripts.daily_nfl_recovery import remaining_after_kickoff


class Kickoff(unittest.TestCase):
    def test_refuse_unrelated_errors_and_started_events(self):
        games = [{"event_id": k, "start_time_utc": f"2026-12-20T{h}:00:00Z"}
                 for k, h in [("first", 18), ("later", 21)]]
        now = dt.datetime.fromisoformat("2026-12-20T18:00:00Z")
        failures = [{"event_id": k, "incident": "FORECAST_COVERAGE_BREACH", "detail": "ValueError:" + why}
                    for k, why in [("first", "START_CROSSED_BEFORE_PERSISTENCE"),
                                   ("later", "NFL_CHECKPOINT_EVENT_ORDER")]]
        def scope(rows, clock=now):
            return remaining_after_kickoff("ValueError: NFL_CHECKPOINT_INFERENCE_FAILED:" + repr(rows),
                                           games, {"first", "later"}, clock)
        self.assertEqual(scope(failures), {"later"})
        self.assertFalse(scope(failures, now - dt.timedelta(seconds=1)))
        self.assertFalse(scope(failures, now + dt.timedelta(hours=3)))
        for bad in ([], failures[:1], failures[::-1], failures * 2, [None],
                    [failures[0], dict(failures[1], detail="DIFFERENT")]):
            self.assertFalse(scope(bad))
