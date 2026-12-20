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
        row = dict(event_id="game")
        coverage = dict(source_run_id="1", source_run_attempt="2", source_code_sha="abc")
        out = dict(trigger="schedule",source_run="1",source_attempt="2",code="abc",sources={},
                   cutoff_utc="time",events={"game":dict(status="RESEARCH_ONLY",computed_utc="later")})
        receipt = dict(producer=dict(execution="github_actions"),verified_event_ids=["game"],
                       nfl_starter_computed_utc={"game":"later"})
        def run():
            return live.verify_next(None,None,coverage,dict(forecasts=[row]),receipt,out,[row])
        with patch.object(live,"_prepare",return_value=()),patch.object(live,"_replay") as replay:
            replay.return_value=dict(status="VERIFIED_REPLAY",availability_features_changed=["OL_out_sum"])
            self.assertEqual(run()["injury_feature_changes"],1)
            replay.side_effect=ValueError("SOURCE_REPLAY")
            self.assertEqual(run()["events"]["game"]["reason"],"SOURCE_REPLAY")
            out["source_run"]="999"
            self.assertEqual(run()["events"]["game"]["reason"],"NOT_LIVE_HOSTED")

    def test_replay_drift(self):
        live._compare(dict(x=1.),dict(x=1.+1e-14))
        with self.assertRaises(ValueError):
            live._compare(dict(x=1.),dict(x=1.001))
