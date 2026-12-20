import unittest
from scripts.daily_card_workflow import mixed_availability_scope


class MixedAvailability(unittest.TestCase):
    def test_bound_holds_only(self):
        stale = {"reason": "AVAILABILITY_STALE"}
        holds = [{"event_id": "a", "source_hold": stale}]
        fresh = {"event": {"start_time_utc": "2026-12-20T19:00:00Z"}, "team_report": {"path": "x"}}
        bundle = {"fit": {"path": "fit"}, "evaluated_utc": "2026-12-20T18:00:00Z",
                  "events": {"a": {"hold": stale}, "b": fresh,
                             "c": dict(fresh, event={"start_time_utc": "2026-12-20T18:00:00Z"})}}
        for enrolled, research in [(False, True), (True, False), (False, False)]:
            self.assertFalse(mixed_availability_scope(bundle, holds, enrolled, research))
        self.assertEqual(mixed_availability_scope(bundle, holds, True, True), {"b"})
        for bad in (holds * 2, [{"event_id": "d"}], [{"event_id": "a", "source_hold": {}}]):
            self.assertFalse(mixed_availability_scope(bundle, bad, True, True))
        bundle["events"]["b"]["hold"] = stale
        self.assertFalse(mixed_availability_scope(bundle, holds, True, True))
