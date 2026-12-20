"""Hosted replay and selection evidence checks for all nine track scopes."""
import json
import os
import unittest

from . import track_audit as audit


class TrackAuditTests(unittest.TestCase):
    def test_refusals(self):
        row = dict(sport="NBA", market="moneyline", side="home", model="a", event_id="1",
                   status="EXCLUDED", diagnostic_status="ADMITTED",
                   diagnostic_cohort="historical-snapshot", diagnostic_settlement="OT",
                   diagnostic_quote_vintage="PRE_START_SNAPSHOT_NOT_AUTHENTICATED_AT_CUTOFF",
                   diagnostic_cutoff="2026-01-01T10:00Z", diagnostic_writer="2026-01-01T10:01Z",
                   diagnostic_quote_retrieval="2026-01-01T10:02Z", start="2026-01-01T11:00Z",
                   diagnostic_p_model=".6", diagnostic_p_market=".5",
                   diagnostic_outcome="1", diagnostic_delta_brier="-.09")
        data = audit.summarize([row, dict(row, diagnostic_status="EXCLUDED")])
        self.assertAlmostEqual(data["NBA"]["ML"]["gap"], -.09)
        self.assertEqual(data["NBA"]["ML"]["excluded"], 1)
        self.assertIsNone(data["CFB-FCS"]["ML"]["gap"])
        for change in (dict(sport="MLS"), dict(sport="CFB"), dict(diagnostic_p_model="nan"),
                       dict(diagnostic_delta_brier="0"), dict(diagnostic_writer=row["start"]),
                       dict(market="spread"), dict(status="ADMITTED")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit.summarize([dict(row, **change)])
        with self.assertRaisesRegex(ValueError, "DUPLICATE"):
            audit.summarize([row, row])

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS") == "true", "Hosted repository evidence")
    def test_nine_tracks(self):
        from pipelines.cards.selection import select, SelectionError
        result = audit.report()
        expected = {"CFB-FBS": 12, "CBB": 54, "NBA": 20, "NHL": 25}
        self.assertEqual(len(result["tracks"]), 9)
        for track, cells in result["tracks"].items():
            with self.subTest(track=track):
                league = track.lower().split("-")[0]
                scope = {}
                if league == "cfb":
                    scope = dict(week=2, division="FBS_VS_FBS" if track == "CFB-FBS" else "FCS_VS_FCS")
                try:
                    profile = select(league, **scope)
                except SelectionError as exc:
                    reason = str(exc).split(":")[0]
                    self.assertEqual(reason, {
                        "CFB-FCS": "CFB_SUBDIVISION_SCOPE_REQUIRED_OR_UNSUPPORTED",
                        "CBB": "NO_TESTED_DEFAULT_FOR_PRODUCT",
                        "NBA": "NO_VERIFIED_TESTED_DEFAULT", "NHL": "NO_VERIFIED_TESTED_DEFAULT",
                        "MLS": "NO_VERIFIED_TESTED_DEFAULT",
                    }.get(track), str(exc))
                else:
                    self.assertIn(track, {"NFL", "CFB-FBS", "MLB", "WNBA"})
                    self.assertFalse(profile["action_authority"])
                    reason = profile["default_model_id"]
                self.assertEqual(set(cells), {"ML", "ATS", "TOTAL"})
                for market, cell in cells.items():
                    self.assertEqual(cell["scanned"], cell["excluded"] + cell["n"])
                    self.assertEqual(cell["n"], expected.get(track, 0) if market == "ML" else 0)
                print("TRACK_AUDIT_HOLD", track, reason, result["sha256"],
                      json.dumps(cells, allow_nan=False), flush=True)
