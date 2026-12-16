"""Synthetic fixtures. No forecast or live source is used by these checks."""
import hashlib
import json
import unittest
from datetime import datetime, timezone

from scripts.epm_snapshot import transcript_sha256, verify


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class TestEpmSnapshot(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2025, 1, 5, 20, tzinfo=timezone.utc)
        tip = "2025-01-06T01:00:00Z"
        self.game = dict(event_id="901", start_utc=tip, away="SAS", home="CLE",
                         home_p=.38, home_margin=-7.2, rounded_scores=True,
                         away_score=122, home_score=114)
        self.snapshot = dict(schema="nba.epm.external.v1", date_pt="2025-01-05",
                             source_url="https://dunksandthrees.com/games?date=2025-01-05",
                             captured_utc="2025-01-05T19:15:00Z",
                             published_utc="2025-01-05T19:00:00Z", games=[self.game])
        comp = dict(id="901", date=tip, status={"type": {"state": "pre"}},
                    competitors=[dict(homeAway=k, team=dict(abbreviation=v))
                                 for k, v in [("home", "CLE"), ("away", "SA")]])
        self.event = dict(id="901", date=tip, status={"type": {"state": "pre"}},
                          competitions=[comp])
        self.schedule = dict(leagues=[dict(slug="nba")], events=[self.event])

    def read(self):
        raw = json.dumps(self.snapshot).encode()
        return verify(self.snapshot, raw, digest(raw), self.schedule, now=self.now)

    def test_external_only_preserves_margin_and_home_orientation(self):
        row, = self.read()
        self.assertEqual((row["home"], row["away"]), ("CLE", "SA"))
        self.assertEqual((row["home_p"], row["home_margin"], row["total"]), (.38, -7.2, 236))
        self.assertEqual((row["disposition"], row["action"]), ("DIAGNOSTIC", "OFF"))
        self.assertNotIn("ats_p", row)
        self.assertNotIn("total_p", row)

    def test_unrounded(self):
        self.game.update(rounded_scores=False, total=235.8)
        self.assertEqual(self.read()[0]["total"], 235.8)

    def test_separate_transcript_requires_two_pins(self):
        source = b"mock original evidence"
        self.snapshot["source_sha256"] = digest(source)
        pin = transcript_sha256(self.snapshot)
        def check(raw, transcript):
            return verify(self.snapshot, raw, digest(source), self.schedule, now=self.now,
                          expected_transcript_sha256=transcript)
        self.assertEqual(check(source, pin)[0]["evidence_mode"], "PINNED_REVIEWED_TRANSCRIPT")
        with self.assertRaises(ValueError):
            check(source + b"!", pin)
        with self.assertRaises(ValueError):
            check(source, None)
        self.game["home_p"] = .7
        with self.assertRaises(ValueError):
            check(source, pin)

    def test_json_identity(self):
        raw = json.dumps(self.snapshot).encode()
        self.game["home_p"] = .9
        with self.assertRaises(ValueError):
            verify(self.snapshot, raw, digest(raw), self.schedule, now=self.now)

    def test_event_rejection(self):
        for change in [dict(away="CLE", home="SAS"), dict(event_id="999"),
                       dict(start_utc="2025-01-06T02:00Z"), dict(home_p=True),
                       dict(home_p=1.2), dict(home_margin=7.2), dict(total=234),
                       dict(rounded_scores="false"), dict(home_p=float("nan")),
                       dict(home_score=-22), dict(rounded_scores=False, total=-2)]:
            with self.subTest(change=change):
                self.snapshot["games"] = [dict(self.game, **change)]
                with self.assertRaises(ValueError):
                    self.read()

    def test_duplicate_event(self):
        self.snapshot["games"].append(self.game)
        with self.assertRaises(ValueError):
            self.read()

    def test_clock(self):
        for published in ["2025-01-05T19:15:01Z", "2025-01-05T10:15"]:
            self.snapshot["published_utc"] = published
            with self.assertRaises(ValueError):
                self.read()
        self.snapshot["published_utc"] = "2025-01-05T19:00:00Z"
        for hour in [18, 25]:
            self.now = datetime(2025, 1, 5 + hour // 24, hour % 24, tzinfo=timezone.utc)
            with self.assertRaises(ValueError):
                self.read()

    def test_wrong_slate(self):
        self.snapshot.update(date_pt="2025-01-06",
                             source_url="https://dunksandthrees.com/games?date=2025-01-06")
        with self.assertRaises(ValueError):
            self.read()

    def test_unsupported_or_duplicate_schedule(self):
        self.schedule["events"].append(self.event)
        with self.assertRaises(ValueError):
            self.read()
        self.schedule["events"].pop()
        self.event["status"]["type"]["state"] = "post"
        with self.assertRaises(ValueError):
            self.read()

    def test_postponed_not_eligible_even_with_pre_state(self):
        self.event["status"]["type"]["name"] = "STATUS_POSTPONED"
        with self.assertRaises(ValueError):
            self.read()

    def test_source_conflict_and_missing_data(self):
        self.snapshot["source_sha256"] = "f" * 64
        with self.assertRaises(ValueError):
            self.read()
        self.snapshot.pop("source_sha256")
        self.snapshot["games"] = []
        with self.assertRaises(ValueError):
            self.read()
