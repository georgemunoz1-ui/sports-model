"""Synthetic readback fixtures only. No customer key or network."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from research.accuracy_v2 import quote_intake as intake
from scripts import issue_173_quote_pilot as pilot


def stamp(minute):
    return datetime(2026, 12, 10, 23, minute, tzinfo=timezone.utc)


def ts(minute):
    return stamp(minute).isoformat()


class PilotTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.quota = {"x-requests-remaining": 3, "x-requests-used": 2, "x-requests-last": 1}
        self.market = dict(key="h2h", last_update=ts(3),
                           outcomes=[dict(name="A", price=-125), dict(name="H", price=110)])
        self.book = dict(key="pilot", last_update=ts(4), markets=[self.market])
        self.event = dict(id="p1", home_team="H", away_team="A", commence_time=ts(50),
                          sport_key="basketball_nba", bookmakers=[self.book])
        self.actual_starts = {"n1": ts(52)}
        self.fixture = dict(home="H", away="A", event_id="n1", provider_event_id="p1", p_home=.4,
                            side="AWAY", scheduled_start=ts(50), issued_at=ts(8),
                            settlement="FULL_GAME_OT", line=None)
        self.plan = dict(book="pilot", frozen_at=ts(1), max_credits=1, max_age_seconds=300,
                         fixtures=[self.fixture])

    def capture(self, status=200):
        folder = self.root / str(len(list(self.root.iterdir())))
        clock = iter(map(stamp, (2, 4, 5)))
        raw = json.dumps([self.event]).encode()
        with patch.dict(os.environ, {"THE_ODDS_API_KEY": "synthetic-pilot-key"}):
            intake.capture.capture("NBA", "h2h", folder, free_plan_confirmed=True,
                                   fetch=lambda *_: (status, self.quota, raw), clock=clock.__next__)
        return folder

    def review(self, folder=None, sealed_at=ts(6)):
        folder = folder or self.capture()
        return intake.review_capture(folder, self.plan, sealed_at=sealed_at,
                                     actual_starts=self.actual_starts,
                                     receipt_sha256=sha256((folder / "receipt.json").read_bytes()).hexdigest())

    def test_complete_pair_is_still_proxy_and_inventory_is_preserved(self):
        self.plan["fixtures"].append(dict(self.fixture, event_id="n2", provider_event_id="p2"))
        report = self.review()
        self.assertEqual((report["planned"], report["proxy_n"], report["authenticated_n"]), (2, 1, 0))
        a, b = report["rows"]
        self.assertEqual((a["reason"], a["model_p_selected"], a["away_odds"]), ("SOURCE_LIMITATION", .6, -125))
        self.assertEqual(b["status"], "HELD")
        self.assertIsNone(a["clv"])
        self.assertFalse(a["authenticated"])

    def test_prestart_and_seal_races(self):
        folder = self.capture()
        for seal in (ts(4), ts(8), ts(9), "naive"):
            self.assertEqual(self.review(folder, seal)["proxy_n"], 0)
        for key, bad in (("scheduled_start", ts(55)),
                         ("settlement", "REGULATION"), ("line", 0), ("side", "HOME"), ("home", "A")):
            with self.subTest(key=key), patch.dict(self.fixture, {key: bad}):
                self.assertEqual(self.review(folder)["proxy_n"], 0)
        for actual in (ts(8), None):
            with patch.dict(self.actual_starts, {"n1": actual}):
                self.assertEqual(self.review(folder)["proxy_n"], 0)
        self.plan["max_age_seconds"] = 299
        self.assertEqual(self.review(folder)["rows"][0]["reason"], "STALE_AT_ISSUE")

    def test_reject_book_update_and_ambiguous_pair(self):
        del self.market["last_update"]
        self.assertEqual(self.review()["rows"][0]["reason"], "BOOK_CLOCK_ONLY")
        self.market["last_update"] = ts(3)
        self.market["outcomes"].append(dict(name="Draw", price=120))
        self.assertEqual(self.review()["proxy_n"], 0)
        self.market["outcomes"] = self.market["outcomes"][:1]
        self.assertEqual(self.review()["proxy_n"], 0)

    def test_corruption_and_claims(self):
        folder = self.capture()
        path = folder / "receipt.json"
        receipt = json.loads(path.read_bytes())
        receipt["quotes"][0]["american_odds"] = 101
        path.write_text(json.dumps(receipt))
        self.assertEqual(self.review(folder)["rows"][0]["reason"], "READBACK_DISAGREEMENT")
        receipt["close_verified"] = True
        path.write_text(json.dumps(receipt))
        self.assertEqual(self.review(folder)["rows"][0]["reason"], "SOURCE_POLICY")
        folder = self.capture()
        (folder / "response.bin").write_bytes(b'[]')
        self.assertEqual(self.review(folder)["rows"][0]["reason"], "RAW_DIGEST")

    def test_quota_and_failure(self):
        for status in (403, 429):
            self.assertEqual(self.review(self.capture(status))["rows"][0]["reason"], f"HTTP_{status}")
        for k, v in (("last", 2), ("remaining", 0), ("used", False)):
            with patch.dict(self.quota, {"x-requests-" + k: v}):
                self.assertEqual(self.review()["rows"][0]["reason"], "QUOTA_HELD")

    def test_duplicate_native_or_provider_event(self):
        for changed in ({"event_id": "n2"}, {"provider_event_id": "p2"}):
            self.plan["fixtures"] = [self.fixture, dict(self.fixture, **changed)]
            with self.assertRaisesRegex(ValueError, "AMBIGUOUS_INVENTORY"):
                self.review()

    def test_authority_overrides_rejected(self):
        with patch.dict(self.fixture, {"close_verified": True}):
            with self.assertRaisesRegex(ValueError, "FIXTURE_SCHEMA"):
                self.review()
        with patch.dict(self.plan, {"qualification": True}):
            with self.assertRaisesRegex(ValueError, "PLAN_SCHEMA"):
                self.review()

    def test_diagnostic_side_and_coin_control(self):
        # Isolate aggregation using synthetic output from the existing ingestion boundary.
        row = dict(sport="NBA", market="moneyline", status="ADMITTED", source_sha256="example",
                   source_index=0, model="fixture", book="pilot", event_id="n1", slate="2026-12-10",
                   p_model=.4, p_market=.52, outcome=0, reasons=[])
        with patch("pipelines.cards.cross_sport_dataset.build_table", return_value=[row]):
            result = intake.reviewed_subset([], book="pilot")
        score, = result["scores"]
        self.assertEqual(score["cohort"], "DIAGNOSTIC_GE_60_UNDERDOG")
        self.assertAlmostEqual(score["same_cohort_model_brier"], .16)
        self.assertAlmostEqual(score["same_cohort_market_brier"], .52**2)
        self.assertEqual(score["coin_brier"], .25)
        self.assertIsNone(result["clv"])
        self.assertFalse(result["action_authority"])

    def hosted(self, *, expected=1, extra=None, code=200, raw=None):
        root = self.root / str(len(list(self.root.iterdir())))
        calls = []

        def fetch(path, params, key):
            calls.append(path)
            self.assertEqual(params["markets"], "h2h")
            self.assertEqual(params["regions"], "us")
            self.assertEqual(path, "/v4/sports/basketball_nba/odds")
            return code, self.quota, raw if raw is not None else json.dumps([self.event]).encode()

        env = dict(GITHUB_RUN_ID="141", GITHUB_SHA="a"*40, GITHUB_REPOSITORY=pilot.REPO,
                   GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="workflow_dispatch",
                   GITHUB_RUN_ATTEMPT="1", CONFIRM_FREE_PLAN_AND_TERMS="true",
                   THE_ODDS_API_KEY="synthetic-hosted-secret")
        env.update(extra or {})
        clock = iter(map(stamp, (1, 2, 4, 5, 6)))
        with patch.dict(os.environ, env):
            digest = pilot.run_once(root, fetch=fetch, clock=clock.__next__)
            self.assertEqual(len(calls), expected)
            result = pilot.verify(root, digest)
            with self.assertRaises(FileExistsError):
                pilot.run_once(root, fetch=self.fail)
            body = (root / "summary.json").read_bytes()
            for forbidden in (b"synthetic-hosted-secret", b"american_odds", b"provider_event_id", b"home_team"):
                self.assertNotIn(forbidden, body)
            (root / "summary.json").write_bytes(body + b" ")
            with self.assertRaisesRegex(ValueError, "ARTIFACT_DIGEST"):
                pilot.verify(root, digest)
        return result

    def test_hosted_budget_guard(self):
        for k, v in (("GITHUB_RUN_ATTEMPT", "2"), ("GITHUB_REF", "refs/heads/dev"),
                     ("GITHUB_EVENT_NAME", "push"), ("CONFIRM_FREE_PLAN_AND_TERMS", "false"),
                     ("THE_ODDS_API_KEY", "")):
            with self.subTest(k=k):
                result = self.hosted(expected=0, extra={k: v})
                self.assertTrue(result["stop"])
                self.assertEqual(result["requests"], 0)

    def test_hosted_aggregate_only(self):
        summary = self.hosted()
        self.assertIsNone(summary["stop"])
        self.assertEqual(summary["market_clock_pairs"], 1)
        self.assertEqual(summary["authenticated_n"], 0)
        self.assertIsNone(summary["clv"])
        self.assertFalse(summary["raw_retained"])
        self.assertEqual(summary["disposition"], "SOURCE_LIMITATION")
        del self.market["last_update"]
        self.assertEqual(self.hosted()["stop"], "SOURCE_LIMITATION")

    def test_hosted_rate_limit_and_credential_echo(self):
        for code in (403, 429):
            summary = self.hosted(code=code, raw=b"synthetic-hosted-secret")
            self.assertEqual(summary["stop"], f"HTTP_{code}")
            self.assertNotIn("raw_sha256", summary)
        self.quota["x-requests-last"] = 2
        self.assertEqual(self.hosted()["stop"], "QUOTA_HELD")

    def test_self_authorized_export_excluded(self):
        f = self.root / "export.json"
        f.write_text(json.dumps({"rows": [dict(league="nba", event="n1", market="moneyline",
                                               status="ADMITTED", clv_status="ADMITTED", clv_pp=55)]}))
        result = intake.reviewed_subset([f], book="pilot")
        self.assertEqual((result["nba_winner_n"], result["cutoff_n"], result["close_n"]), (1, 0, 0))
        self.assertIn("EXPORT_NOT_INDEPENDENTLY_REVIEWED", result["excluded"])
        self.assertIsNone(result["clv"])
        self.assertEqual(result["scores"], [])


if __name__ == "__main__":
    unittest.main()
