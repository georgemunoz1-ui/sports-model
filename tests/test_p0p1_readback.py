"""Offline regressions for the historical evidence reader."""
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from scripts import research_coverage_readback as reader
from scripts.p0p1_replay_retained import verify_replay


class ReadbackTests(unittest.TestCase):
    def test_substitute_model_rejected(self):
        for league in reader.LEAGUES:
            with self.subTest(league=league), self.assertRaisesRegex(ValueError,"UNREVIEWED_MODEL|AVAILABILITY_FIT_UNENROLLED"):
                reader.check_model_identity(league,[{"forecast_status":"FORECAST_GENERATED", "model_id":"challenger"}])

    def test_no_evidence_is_unknown(self):
        r=reader.build(Path("missing-inputs"),"2026-12-13","123","1","a"*40,"2026-12-13T01:00:00Z")
        for field in ("verified_winner_rows","verified_paired_score_draws","observed_winner_rows",
                      "observed_paired_score_draws"):
            self.assertIsNone(r[field])
        self.assertEqual(r["winner_leagues_counted"],[])

    def test_failure_cannot_claim_or_mask_a_card(self):
        producer=dict(runtime={"python":"3"},commit="b"*40,execution="github_actions",
                      code_changes_sha256=None,run_id="123",run_attempt="1")
        receipt=dict(stage="nba",date="2026-12-13",producer=producer)
        for changes in (dict(status="VERIFIED_NATIVE_OUTPUT"),dict(status="PARTIAL_NATIVE_OUTPUT"),
                        dict(status="BLOCKED_OR_FAILED",reason="error",card="card.json"),
                        dict(status="BLOCKED_OR_FAILED",reason="error",native_forecast_count=True),
                        dict(status="BLOCKED_OR_FAILED",reason="error",verified_event_ids=["NBA:1"]),
                        dict(status="INVENTED"),dict(status="AVAILABILITY_FIT_UNENROLLED")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                reader.validate_status(Path("."),dict(receipt,**changes),{})

    def test_identity_includes_orientation_and_start(self):
        f=dict(event_id="NBA:101",home_team="a",away_team="b",start_time_utc="2026-12-13T18:00Z")
        reader.match_rows([dict(f,start_time_utc="2026-12-13T10:00-08:00")],[f])
        for other in (dict(f,home_team="b",away_team="a"),dict(f,start_time_utc="2026-12-13T19:00Z")):
            with self.assertRaisesRegex(ValueError,"FIXTURE_IDENTITY"):
                reader.match_rows([other],[f])

    def test_bad_joint_count_keeps_only_winner(self):
        r=dict(stage="mls",date="2026-12-13",card="card.json",card_sha256="x",verified_event_ids=["MLS:1"],
               retained_winner_draws_verified=100000,status="PARTIAL_NATIVE_OUTPUT",finished_at_utc="2026-12-13T17:00Z")
        c=dict(date=r["date"],league="mls",as_of_utc="2026-12-13T15:00Z",generated_at_utc="2026-12-13T16:00Z",
               simulation_count=100000,forecasts=[dict(model_id="mls.initial_causal_score.research.v1",event_id="MLS:1",forecast_status="FORECAST_GENERATED",
                                                       start_time_utc="2026-12-13T18:00Z")])
        with (patch.object(reader,"member"),patch.object(reader,"digest",return_value="x"),
              patch.object(reader,"read",return_value=c),patch.object(reader,"check_card_bindings"),
              patch("scripts.ranking_approvals.research_only"),patch("scripts.daily_card_workflow.verify_draws",return_value=r),
              patch("scripts.card_simulation_view.samples",return_value=(np.array([2]),np.array([1]),100000))):
            row,=reader.read_card(Path("."),r,{})
        self.assertEqual(row["winner_draws"],100000)
        self.assertIsNone(row["paired_scores"])
        self.assertEqual(row["paired_score_reason"],"JOINT_DRAW_COUNT")

    def test_initial_replay_requires_thirteen_nfl_rows(self):
        p=dict(run="49090234978",day="2026-12-13",attempt="1",commit="a"*40,
               artifacts=[dict(stage=k) for k in reader.STAGES])
        stages={k:dict(receipt_status="ACQUIRED") for k in reader.STAGES}
        stages["cbb"].update(winner_rows_readback=26,paired_score_draws_readback=2600000)
        for k,n in (("nba",6),("nhl",4)):
            stages[k].update(receipt_status="AVAILABILITY_FIT_UNENROLLED",winner_rows_readback=0,
                             fixture_rows=[{}]*n,provider_identity_match=True)
        stages["nfl"].update(receipt_status="PARTIAL_NATIVE_OUTPUT",winner_rows_readback=12,
                             winner_draws_readback=1200000,paired_score_draws_readback=None)
        report=dict(date=p["day"],source_run_id=p["run"],source_run_attempt="1",source_code_sha=p["commit"],stages=stages)
        with self.assertRaisesRegex(ValueError,"NFL_REPLAY"):
            verify_replay(p,report)

    def test_empty_cbb_replay_is_only_a_complete_hold_inventory(self):
        row = dict(event_id="CBB:1", forecast_status="UNAVAILABLE", reason="NOT_SCHEDULED_PRE_START")
        card = dict(forecasts=[row], forecast_count=0)
        r = dict(status="PARTIAL_NATIVE_OUTPUT", native_forecast_count=0, verified_event_ids=[],
                 held_or_excluded_rows=1, retained_paired_draws_verified=0,
                 fixture_dispositions=[dict(event_id="CBB:1", native_reason=row["reason"],
                                            disposition="MISSED_PREGAME_WINDOW")])
        v = dict(frozen_rows=1, forecasts_replayed=0, paired_draws_replayed=0,
                 simultaneous_dkw_99pct_tolerance=0., max_absolute_margin_or_total_cdf_error=0.)
        check = reader.cbb_replay_tolerance
        self.assertEqual(check(r, card, v, set()), 0)
        for key, bad in (("frozen_rows", 0), ("forecasts_replayed", False),
                         ("paired_draws_replayed", 1), ("max_absolute_margin_or_total_cdf_error", .001),
                         ("simultaneous_dkw_99pct_tolerance", .01),
                         ("simultaneous_dkw_99pct_tolerance", float("nan"))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check(r, card, {**v, key: bad}, set())
        for change in [dict(status="VERIFIED_NATIVE_OUTPUT"), dict(verified_event_ids=["CBB:1"]),
                       dict(held_or_excluded_rows=0), dict(retained_paired_draws_verified=1),
                       dict(fixture_dispositions=[dict(event_id="CBB:1", disposition="FORECAST_GENERATED")])]:
            with self.assertRaises(ValueError):
                check({**r, **change}, card, v, set())
        for change in [dict(reason=None), dict(forecast_status="FORECAST_GENERATED")]:
            with self.assertRaises(ValueError):
                check(r, dict(card, forecasts=[dict(row, **change)]), v, set())
        r.update(held_or_excluded_rows=0, retained_paired_draws_verified=100000,
                 verified_event_ids=["CBB:1"], native_forecast_count=1)
        card.update(forecast_count=1)
        v.update(forecasts_replayed=1, paired_draws_replayed=100000)
        with self.assertRaisesRegex(ValueError, "VERIFIER_TOLERANCE"):
            check(r, card, v, {"CBB:1"})
        v.update(simultaneous_dkw_99pct_tolerance=.01)
        self.assertEqual(check(r, card, v, {"CBB:1"}), .01)
