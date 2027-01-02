#!/usr/bin/env python3
"""Regression tests for forecast_absence_audit — fail-closed taxonomy, anti-laundering, wiring map."""
import unittest
from .forecast_absence_audit import *

# ------------------------ selftest (repo convention: python -m unittest) ------------------------

class TestForecastAbsenceAudit(unittest.TestCase):
    def _art(self, **kw):
        base = dict(producer="slate_native", league="CBB", artifact_sha256="ab" * 32,
                    n_events_eligible=4, approved_models=["totals_v3"], timing_ok=True,
                    schedule_ok=True)
        base.update(kw)
        return ProducerArtifact(**base)

    def test_out_of_scope_is_informational_not_failure(self):
        c = classify(self._art(n_events_eligible=0))
        self.assertEqual(c.absence_class, AbsenceClass.OUT_OF_SCOPE)
        self.assertEqual(SEVERITY[c.absence_class], "informational")

    def test_model_not_approved_is_structural_not_outage(self):
        c = classify(self._art(approved_models=[]))  # CFB bowls: no approved model
        self.assertEqual(c.absence_class, AbsenceClass.MODEL_NOT_APPROVED)
        self.assertEqual(SEVERITY[c.absence_class], "amber_structural")

    def test_timing_and_schedule_holds_are_recoverable(self):
        self.assertEqual(classify(self._art(timing_ok=False)).absence_class, AbsenceClass.TIMING_HOLD)
        self.assertEqual(classify(self._art(schedule_ok=False)).absence_class, AbsenceClass.SCHEDULE_HOLD)

    def test_unexplained_absence_fails_closed(self):
        # Events eligible, model approved, gates open, no forecast => RED, not green
        c = classify(self._art())
        self.assertEqual(c.absence_class, AbsenceClass.PIPELINE_FAILURE)

    def test_claim_cannot_launder_failure_as_hold(self):
        artifact = self._art()  # truth: PIPELINE_FAILURE
        forged = AbsenceClaim(league="CBB", absence_class=AbsenceClass.TIMING_HOLD,
                              gate_id="handmade", evidence_ref="ab" * 32,
                              evaluated_at_utc=datetime.now(timezone.utc), events_seen=4)
        with self.assertRaises(AbsenceError):
            validate_claim(forged, artifact)

    def test_rollup_red_only_on_pipeline_failure(self):
        r = rollup([classify(self._art(n_events_eligible=0, league="NFL")),
                    classify(self._art(approved_models=[], league="CFB"))])
        self.assertEqual(r["health"], "AMBER")
        self.assertEqual(r["exit_code"], 0)
        r2 = rollup([classify(self._art())])
        self.assertEqual(r2["health"], "RED")
        self.assertEqual(r2["exit_code"], 1)


class TestExceptionMapping(unittest.TestCase):
    def test_mapped_labels(self):
        for exc, want in [("late forecast", "TIMING_HOLD"),
                          ("1 matching stages", "SCHEDULE_HOLD"),
                          ("stage not authorized for research import", "PIPELINE_FAILURE")]:
            r = classify_exception({}, exc, "CBB", "ab" * 32)
            self.assertEqual(r["absence_class"], want, exc)

    def test_unknown_error_fails_closed_with_mode(self):
        r = classify_exception({}, "KeyError: 'goalie_confirmed'", "NHL", "ab" * 32)
        self.assertEqual(r["absence_class"], "PIPELINE_FAILURE")
        self.assertEqual(r["failure_mode"], "FORECAST_RAISED")

    def test_check2_failure_mode_respected(self):
        routed = classify_exception({}, "KeyError: 'x'", "NFL", "ab" * 32)
        self.assertEqual(routed["failure_mode"], "FORECAST_RAISED")
        clocked = classify_exception({}, "late forecast", "CBB", "ab" * 32)
        self.assertEqual(clocked["failure_mode"], "STALE_HOLD")

    def test_check3_window_direction(self):
        # 700 min before tip, window 60-300 -> still open (recoverable)
        d = timing_hold_recoverable(offset_min=-700, window_lo_min=60, window_hi_min=300, now_to_start_min=700)
        self.assertTrue(d["window_still_open"]); self.assertFalse(d["already_started"])
        # fixture already started -> escalate, NOT recoverable
        d2 = timing_hold_recoverable(offset_min=-700, window_lo_min=60, window_hi_min=300, now_to_start_min=-30)
        self.assertFalse(d2["window_still_open"]); self.assertTrue(d2["already_started"]); self.assertTrue(d2["escalate"])
