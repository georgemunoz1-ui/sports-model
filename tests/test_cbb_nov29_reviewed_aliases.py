"""Two reviewed identities; unchanged native reconciliation refusal contracts."""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import capture_cbb_daily as collector
from scripts.cbb_reconciliation_gate import load_evidence, target_gate


FIXTURE = json.loads((Path(__file__).parent / "fixtures" /
                      "cbb_reviewed_aliases_20261129.json").read_text())
ROWS = FIXTURE["reviewed_rows"]
DAY = dt.date(2026, 11, 29)
CLOCK = "2026-11-29T11:28:34+00:00"  # Explicit unit-test clock, never a new observation.


def mocked_sources(events):
    """Synthetic response envelopes around retained field projections, for tests only."""
    contests = [row["ncaa_contest"] for row in ROWS]
    members = {str(i) for i in range(500)} | {
        t["id"] for e in events for t in e["competitions"][0]["competitors"]}
    def get(output, url):
        if url.startswith(collector.STANDINGS):
            body = {"season": {"year": 2027}, "children": [{"standings": {
                "entries": [{"team": {"id": i}} for i in sorted(members)]}}]}
        elif url.startswith(collector.ESPN + "scoreboard"):
            body = {"events": events}
        elif url.startswith(collector.ESPN + "summary"):
            eid = url.rsplit("=", 1)[1]
            body = {"header": next(e for e in events if e["id"] == eid), "pickcenter": []}
        else:
            assert url in (collector.ncaa_url(DAY), collector.ncaa_url(DAY + dt.timedelta(days=1)))
            body = {"data": {"contests": contests}}
        raw = json.dumps(body, sort_keys=True).encode()
        pin = hashlib.sha256(raw).hexdigest()
        file = "raw/" + pin + ".json"
        collector.write_once(output / file, raw)
        return raw, {"url": url, "file": file, "sha256": pin, "retrieved_at_utc": CLOCK}
    return get


class ReviewedAliasTests(unittest.TestCase):
    def test_actual_alias_rows_are_unique_direct_exact_tip(self):
        for row in ROWS:
            with self.subTest(event=row["event_id"]):
                event, contest = row["espn_event"], row["ncaa_contest"]
                self.assertEqual(collector.candidate_orientation(event, contest), "DIRECT")
                self.assertEqual(collector.REVIEWED_NCAA_ALIASES[row["espn_team_id"]],
                                 tuple(row["reviewed_ncaa_alias"]))
                with patch.dict(collector.REVIEWED_NCAA_ALIASES):
                    del collector.REVIEWED_NCAA_ALIASES[row["espn_team_id"]]
                    self.assertIsNone(collector.candidate_orientation(event, contest))
                events = {event["id"]: (None, event, row["espn_source"])}
                official = {contest["contestId"]: (contest, row["ncaa_source"])}
                matches, claims = collector.candidate_claims(events, official)
                self.assertEqual(matches, {event["id"]: [contest["contestId"]]})
                self.assertEqual(claims[contest["contestId"]], 1)
                result = collector.reconcile_event(event, row["espn_source"], contest, row["ncaa_source"])
                self.assertEqual((result["status"], result["issues"]), ("PENDING", []))
                self.assertEqual((result["tip_policy"], result["tip_delta_seconds"]), ("EXACT", 0))
                self.assertIs(result["tip_accepted"], True)

    def test_reviewed_alias_requires_exact_id_short_and_seo(self):
        for row in ROWS:
            for changed in ("id", "nameShort", "seoname"):
                with self.subTest(event=row["event_id"], changed=changed):
                    team = copy.deepcopy(next(t["team"] for t in row["espn_event"]["competitions"][0]["competitors"]
                                              if t["id"] == row["espn_team_id"]))
                    official = copy.deepcopy(next(t for t in row["ncaa_contest"]["teams"]
                                                  if t["nameShort"] == row["reviewed_ncaa_alias"][0]))
                    self.assertTrue(collector.same_team(team, official))
                    if changed == "id":
                        team["id"] = "unreviewed-team-id"
                    else:
                        official[changed] = "unreviewed-identity"
                    self.assertFalse(collector.same_team(team, official))

    def test_alias_does_not_admit_unverified_reversal_or_tip_difference(self):
        for row in ROWS:
            with self.subTest(event=row["event_id"]):
                event, contest = copy.deepcopy(row["espn_event"]), copy.deepcopy(row["ncaa_contest"])
                event["competitions"][0]["neutralSite"] = True
                for team in contest["teams"]:
                    team["isHome"] = not team["isHome"]
                self.assertNotIn("neutralSite", contest)
                self.assertNotIn("venue", contest)
                self.assertEqual(collector.candidate_orientation(event, contest), "REVERSED")
                self.assertFalse(collector.neutral_venue_verified(event, contest))
                self.assertFalse(collector.match_ncaa(event, contest))
                result = collector.reconcile_event(event, row["espn_source"], contest, row["ncaa_source"])
                self.assertEqual(result["status"], "IDENTITY_NOT_CROSS_CHECKED")

                contest = copy.deepcopy(row["ncaa_contest"])
                contest["startTimeEpoch"] -= 1800
                result = collector.reconcile_event(row["espn_event"], row["espn_source"], contest, row["ncaa_source"])
                self.assertEqual(result["status"], "TIP_RECONCILIATION_REQUIRED")
                self.assertEqual(result["tip_policy"], "UNRESOLVED")
                self.assertIs(result["tip_accepted"], False)
                self.assertEqual(collector.TIP_TOLERANCE_SECONDS, 60)

    def test_new_capture_passes_native_gate_but_old_mapping_capture_cannot_be_relabeled(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "utc", return_value=CLOCK):
            root = Path(tmp)
            events = [row["espn_event"] for row in ROWS]
            old = root / "old-mapping"
            with patch.dict(collector.REVIEWED_NCAA_ALIASES):
                for row in ROWS:
                    del collector.REVIEWED_NCAA_ALIASES[row["espn_team_id"]]
                result = collector.daily(DAY, old, get=mocked_sources(events))
                self.assertTrue(all(r["status"] == "IDENTITY_NOT_CROSS_CHECKED" for r in result["events"]))
                old_pin = hashlib.sha256((old / "manifest.json").read_bytes()).hexdigest()
                load_evidence(old, old_pin, DAY, dt.datetime.fromisoformat(CLOCK))
            with self.assertRaisesRegex(ValueError, "RECONCILIATION_REPLAY_MISMATCH"):
                load_evidence(old, old_pin, DAY, dt.datetime.fromisoformat(CLOCK))

            new = root / "new-mapping"
            result = collector.daily(DAY, new, get=mocked_sources(events))
            self.assertEqual(result["status"], "RECONCILED")
            new_pin = hashlib.sha256((new / "manifest.json").read_bytes()).hexdigest()
            evidence = load_evidence(new, new_pin, DAY, dt.datetime.fromisoformat(CLOCK))
            for event in events:
                sides = collector.sides(event["competitions"][0])
                target = {"id": event["id"], "h": sides["home"]["id"], "a": sides["away"]["id"],
                          "neutral": event["competitions"][0]["neutralSite"], "utc": event["date"]}
                hold, proof = target_gate(target, evidence, dt.datetime.fromisoformat(CLOCK))
                self.assertIsNone(hold)
                self.assertEqual(proof["tip_policy"], "EXACT")

    def test_alias_does_not_bypass_duplicate_claim_accounting(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(collector, "utc", return_value=CLOCK):
            events = copy.deepcopy([row["espn_event"] for row in ROWS])
            duplicate = copy.deepcopy(events[0])
            duplicate["id"] = duplicate["competitions"][0]["id"] = "999999991"
            events.append(duplicate)
            result = collector.daily(DAY, Path(tmp) / "duplicated", get=mocked_sources(events))
            rows = {row["event_id"]: row for row in result["events"]}
            for eid in (ROWS[0]["event_id"], "CBB:999999991"):
                self.assertEqual(rows[eid]["status"], "IDENTITY_NOT_CROSS_CHECKED")
                self.assertEqual(rows[eid]["candidate_contest_ids"], [ROWS[0]["ncaa_contest"]["contestId"]])
                self.assertIsNone(rows[eid]["ncaa_contest_id"])
            self.assertEqual(rows[ROWS[1]["event_id"]]["status"], "PENDING")


if __name__ == "__main__":
    unittest.main()
