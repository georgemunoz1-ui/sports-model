"""Offline contract checks for each hosted producer. These never run inference."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts import daily_card_workflow as daily
from scripts import research_coverage_readback as reader


class HostedModels(unittest.TestCase):
    day = "2026-12-22"
    run_id = "123"
    attempt = "1"
    commit = "a" * 40
    when = "2026-12-22T16:00:00Z"

    def test_all_eight_receipt_contracts(self):
        # Synthetic blocked stages exercise real manifest, provenance, clock,
        # authority, and status checks without an authenticated live feed.
        leagues = {"cbb", "nba", "nhl", "nfl", "cfb", "mlb", "wnba", "mls"}
        self.assertEqual(set(reader.LEAGUES), leagues)
        self.assertEqual(set(daily.LEAGUES), leagues)
        producer = dict(commit=self.commit, execution="github_actions", run_id=self.run_id,
                        run_attempt=self.attempt, code_changes_sha256=None, runtime={"python": "test"})

        def inspect():
            result = reader.build(base, self.day, self.run_id, self.attempt, self.commit, self.when)
            self.assertFalse(result["action_authority"] or result["market_overlay"] or
                             result["official_release"] or result["registration_eligible"])
            self.assertEqual((result["official_units"], result["qualification"]), (0, "NO_PICK"))
            self.assertIsNone(result["verified_winner_rows"])
            self.assertIsNone(result["verified_paired_score_draws"])
            self.assertEqual(result["native_execution"]["leagues_with_winner_evidence"], [])
            return result["native_execution"]["outcomes"]

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(inspect(), dict.fromkeys(leagues, "ARTIFACT_ABSENT"))
            for league in sorted(leagues):
                with self.subTest(league=league):
                    stage = base / f"evidence-{league}-{self.day}-{self.run_id}-{self.attempt}"
                    stage.mkdir()
                    receipt = dict(schema="sports.daily_card_stage.v1", stage=league, date=self.day,
                                   run_id=self.run_id, run_attempt=self.attempt, code_sha=self.commit,
                                   producer=producer, started_at_utc=self.when, finished_at_utc=self.when,
                                   status="BLOCKED_OR_FAILED", reason="SYNTHETIC_TEST_HOLD",
                                   action_authority=False, official_units=0, qualification="NO_PICK",
                                   research_only=True, market_overlay=False, official_release=False,
                                   registration_eligible=False, publication_eligible=False)
                    for mutations, expected in [
                        ({}, "PRODUCER_BLOCKED"),
                        ({"run_attempt": "2"}, "EVIDENCE_REJECTED"),
                        ({"market_overlay": True}, "EVIDENCE_REJECTED"),
                        ({"status": "VERIFIED_NATIVE_OUTPUT"}, "EVIDENCE_REJECTED"),
                    ]:
                        (stage / "stage_receipt.json").write_text(json.dumps({**receipt, **mutations}))
                        (stage / "stage_manifest.json").write_text(json.dumps(
                            daily.manifest(stage, "stage_manifest.json")))
                        self.assertEqual(inspect()[league], expected)
                    (stage / "stage_receipt.json").write_bytes(b"{}")
                    self.assertEqual(inspect()[league], "EVIDENCE_REJECTED")

    def test_zero_game_hold_and_partial_do_not_inflate_execution(self):
        cases = {
            "nba": ("AVAILABILITY_FIT_UNENROLLED", 0, "HELD"),
            "nhl": ("AVAILABILITY_SOURCE_HELD", 0, "HELD"),
            "cfb": ("BLOCKED_OR_FAILED", None, "PRODUCER_BLOCKED"),
            "mlb": (daily.EMPTY_PROVIDER, 0, "NO_EVENTS_IN_SOURCE_SCOPE"),
            "wnba": ("PARTIAL_NATIVE_OUTPUT", 0, "NO_VERIFIED_OUTPUT"),
            "mls": (reader.UNKNOWN, None, "EVIDENCE_REJECTED"),
            "cbb": ("PARTIAL_NATIVE_OUTPUT", 6, "PARTIAL_WINNERS_READ_BACK"),
            "nfl": ("VERIFIED_NATIVE_OUTPUT", 1, "WINNERS_READ_BACK"),
        }
        result = reader.native_execution({
            k: dict(receipt_status=v[0], winner_rows_readback=v[1]) for k, v in cases.items()})
        self.assertEqual(result["outcomes"], {k: v[2] for k, v in cases.items()})
        self.assertEqual(set(result["leagues_with_winner_evidence"]), {"cbb", "nfl"})
