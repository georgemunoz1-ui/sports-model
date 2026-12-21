"""Offline controls only. No test fixture can stand in for a hosted receipt."""
from unittest import TestCase
from unittest.mock import patch

from . import live_personnel_readback as live


class Readback(TestCase):
    def test_case_ledger(self):
        self.assertEqual([k for k,v in live.TARGETS.items() if v.startswith("CONFIRMED")],
                         ["2026_15_JAX_HOU"])
        self.assertEqual(sum(v=="OPEN_HYPOTHESIS" for v in live.TARGETS.values()),3)

    def test_missing_or_wrong_trigger(self):
        rows = [{"event_id":"game"},{"event_id":"other"}]
        card = dict(forecasts=rows)
        for out in (None,dict(trigger="pull_request",events={"game":dict(status="RESEARCH_ONLY")})):
            summary = live.verify_next(None,None,{},card,{},out,rows)
            self.assertEqual(summary["verified"],0)
            self.assertEqual(len(summary["events"]),2)
            self.assertFalse(summary["action_authority"])

    def test_positive_control_and_errors(self):
        day = "2026-12-20"
        cutoff, generated, computed, start = [day+f"T{h}:00:00Z" for h in (14,15,16,17)]
        row = dict(event_id="game", start_time_utc=start)
        coverage = dict(source_run_id="1", source_run_attempt="2", source_code_sha="abc", date=day)
        item = dict(status="RESEARCH_ONLY", computed_utc=computed)
        out = dict(trigger="schedule",source_run="1",source_attempt="2",code="abc",sources={},
                   date=day, cutoff_utc=cutoff, events={"game":item})
        producer = dict(execution="github_actions", commit="abc", run_id="1", run_attempt="2")
        receipt = dict(producer=producer,verified_event_ids=["game"],started_at_utc=cutoff,
                       finished_at_utc=start, nfl_starter_computed_utc={"game":computed})
        card = dict(forecasts=[row], as_of_utc=cutoff, generated_at_utc=generated)
        games = [row]
        def run():
            return live.verify_next(None,None,coverage,card,receipt,out,games)
        with patch.object(live,"_prepare",return_value=()),patch.object(live,"_replay") as replay:
            replay.return_value=dict(status="VERIFIED_REPLAY",availability_features_changed=["OL_out_sum"],
                                     qb_features_changed=[])
            self.assertEqual(run()["injury_feature_changes"],1)
            self.assertTrue(run()["complete"])
            self.assertFalse(run()["native_consumption_verified"])
            games.append(dict(event_id="other"))
            partial = run()
            self.assertEqual((partial["status"],partial["verified"],partial["held"]),("HOLD",1,1))
            games.pop()
            for stamp in (cutoff,start,"2026-12-20T16:00:00"):
                item["computed_utc"] = receipt["nfl_starter_computed_utc"]["game"] = stamp
                self.assertEqual(run()["verified"],0)
            item["computed_utc"] = receipt["nfl_starter_computed_utc"]["game"] = computed
            producer["commit"] = "wrong"
            self.assertEqual(run()["events"]["game"]["reason"],"STARTER_PRODUCER")
            producer["commit"] = "abc"
            replay.side_effect=ValueError("SOURCE_REPLAY")
            self.assertEqual(run()["events"]["game"]["reason"],"SOURCE_REPLAY")
            out["source_run"]="999"
            self.assertEqual(run()["events"]["game"]["reason"],"NOT_LIVE_HOSTED")

    def test_replay_drift(self):
        live._compare(dict(x=1.),dict(x=1.+1e-14))
        with self.assertRaises(ValueError):
            live._compare(dict(x=1.),dict(x=1.001))

    def test_session_chronology_and_fit(self):
        day = "2026-12-20"
        report = dict(schema="sports.daily_nfl_weekly_status_capture.v1", action_authority=False,
                      date=day, finished_at_utc=day+"T14:00:00Z")
        package = dict(captured_at_utc=day+"T14:01:00Z", model_digest="fit")
        binding = dict(date=day, action_authority=False, model_file_sha256="model")
        def check():
            live._session_check(report, package, binding, day, day+"T14:02:00Z", "model", "fit")
        check()
        for target, key, value in ((binding,"action_authority",True), (binding,"date","2026-12-19"),
                                   (package,"model_digest","different"), (report,"schema","other"),
                                   (package,"captured_at_utc",day+"T13:59:59Z"),
                                   (package,"captured_at_utc",day+"T14:02:01Z")):
            with patch.dict(target, {key:value}), self.assertRaises(ValueError):
                check()

    def test_nested_trace_type_and_finiteness(self):
        for a,b in (([True],[1]),([1],[1,2]),(float("inf"),float("inf")),({"a":1},[])):
            with self.assertRaises(ValueError):
                live._compare(a,b)
