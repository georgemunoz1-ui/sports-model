"""Synthetic source receipts. No model, live request or retrospective issuance."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import daily_card_workflow as daily, nfl_personnel_evidence as audit
from scripts.nfl_official_status import retain

DAY, KEY = "2026-12-20", "2026_15_JAX_HOU"
TIME = DAY + "T17:00:00Z"
START = DAY + "T18:00:00Z"
URL = "https://www.nfl.com/news/nfl-week-15-injury-report-2026-season"


def article(url, jax, hou):
    return (f'<link rel="canonical" href="{url}"><time dateTime="{DAY}T16:00:00Z"></time>'
            f'<h3>JAGUARS</h3><ul><li>{jax}</li></ul><h3>TEXANS</h3><ul><li>{hou}</li></ul>').encode()


class Personnel(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, GITHUB_RUN_ID="10", GITHUB_RUN_ATTEMPT="1", GITHUB_SHA="a"*40)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name)
        self.stage = self.root / "artifact"
        self.stage.mkdir()
        self.inputs = self.root / "inputs" / DAY
        op = self.inputs / "operational"
        schedule = op / "nfl/games.csv"
        schedule.parent.mkdir(parents=True)
        schedule.write_text("game_id,season,week,gameday,game_type,gametime,away_team,home_team,"
                            "away_qb_id,home_qb_id,away_qb_name,home_qb_name\n"
                            f"{KEY},2026,15,{DAY},REG,13:00,JAX,HOU,00-0036971,00-0039163,Trevor Lawrence,C.J. Stroud\n")
        sha = daily.digest(schedule)
        rec = dict(filename="games.csv", status="captured", source_url=daily.NFL_URL, sha256=sha,
                   retrieved_at_utc=DAY+"T16:00Z", requested_at_utc=DAY+"T15:59Z")
        daily.write(op/"nfl/receipt.json", [rec])
        daily.write(op/"report.json", {"nfl_sources": [rec]})
        daily.write(self.inputs.parent/"stage_manifest.json", daily.manifest(self.inputs.parent))
        self.folder = self.root / "official-status"
        weekly = self.folder / "weekly"
        source = retain(weekly, article(URL,"OUT: QB Trevor Lawrence (ankle)", "No game status designations"))
        receipt = retain(weekly, json.dumps(dict(url=URL, status=200, start_utc=DAY+"T16:03Z",
                                                 fetched_utc=DAY+"T16:04Z", sha256=source["sha256"])).encode())
        daily.write(weekly/"manifest.json", dict(source=source, receipt=receipt))
        self.report = dict(schema="sports.daily_nfl_weekly_status_capture.v1", run_id="10", run_attempt="1",
                           season=2026, week=15, date=DAY, action_authority=False, source_code_sha="a"*40,
                           operational_stage_manifest_sha256=daily.digest(self.inputs.parent/"stage_manifest.json"),
                           schedule_sha256=sha, started_at_utc=DAY+"T16:02Z", finished_at_utc=DAY+"T16:10Z",
                           status="CAPTURED_SOURCE_ONLY", descriptor_sha256=daily.digest(weekly/"manifest.json"),
                           source_sha256=source["sha256"], receipt_sha256=receipt["sha256"])
        self.qbs = {"JAX": {"id":"00-0036971"}, "HOU": {"id":"00-0039163"}}
        event = dict(event_id=KEY, away_team="JAX", home_team="HOU", start_time_utc=START)
        admission = dict(personnel=dict(state=dict(quarterbacks=self.qbs)))
        d = dict(cutoff_utc=TIME, event=event, assimilation=dict(schedule_sha256=sha),
                 audit=dict(recovered_model=dict(context_admission=admission)))
        self.card = dict(as_of_utc=TIME, forecasts=[dict(event, diagnostics=d)])

    def run_fixture(self):
        daily.write(self.folder/"capture_result.json", self.report)
        daily.write(self.folder/"stage_manifest.json", daily.manifest(self.folder,"stage_manifest.json"))
        before = json.dumps(self.card)
        result = audit.build_personnel(DAY,self.inputs,self.stage,self.card)
        self.assertEqual(before,json.dumps(self.card))
        path = self.stage/result["nfl_personnel_path"]
        self.assertEqual(result["nfl_personnel_sha256"],daily.digest(path))
        self.assertEqual(result["nfl_personnel_holds"],1)
        item = daily.read(path)
        self.assertFalse(item["selected_qb_arm_injury_input_consumed"])
        self.assertFalse(item["action_authority"])
        event = item["events"][KEY]
        self.assertFalse(event["qb_confirmed"])
        self.assertEqual(event["status"],"HOLD")
        return event

    def test_weekly_out_does_not_wait_for_inactives(self):
        result = self.run_fixture()
        self.assertTrue(result["weekly_verified"])
        self.assertIn("JAX:SCHEDULED_QB_OUT",result["reasons"])
        self.assertTrue(result["teams"]["JAX"]["scheduled_qb_out"])
        self.assertEqual(result["teams"]["HOU"]["designations"],[])
        self.assertIs(result["teams"]["HOU"]["scheduled_qb_out"], False)
        self.assertIsNone(result["teams"]["HOU"]["scheduled_qb_inactive"])

    def test_same_day_inactive_bound_even_if_weekly_stale(self):
        url = audit.inactive_url(2026,15)
        with patch.object(audit,"urlopen") as request, patch.object(daily,"now",return_value=daily.instant(DAY+"T16:05Z")):
            response = request.return_value.__enter__.return_value
            response.geturl.return_value = url
            response.status = 200
            response.read.return_value = article(url,"QB Trevor Lawrence","QB Other Name (emergency third QB)")
            self.report["inactive_source"] = audit.capture_inactives(DAY,2026,15,self.folder)
        self.report["status"] = "HELD_STALE_EDITION"
        result = self.run_fixture()
        self.assertFalse(result["weekly_verified"])
        self.assertIn("JAX:SCHEDULED_QB_INACTIVE",result["reasons"])
        self.assertIsNone(result["teams"]["HOU"]["scheduled_qb_inactive"])

    def test_cross_team_assignment(self):
        self.qbs["JAX"],self.qbs["HOU"] = self.qbs["HOU"],self.qbs["JAX"]
        result = self.run_fixture()
        self.assertIn("JAX:QB_ID_OR_NAME_UNRESOLVED",result["reasons"])
        self.assertNotIn("JAX:SCHEDULED_QB_OUT",result["reasons"])

    def test_unmatched_out_and_suffix_matching(self):
        original = audit.decode
        def other_qb(*args):
            return [dict(p, full_name="Another QB") for p in original(*args)]
        with patch.object(audit, "decode", side_effect=other_qb):
            result = self.run_fixture()
        self.assertIsNone(result["teams"]["JAX"]["scheduled_qb_out"])
        self.assertIn("JAX:UNRESOLVED_QB_OUT",result["reasons"])
        self.assertEqual(audit._name("C.J. Stroud, Jr."), audit._name("CJ Stroud"))

    def test_schedule_changed(self):
        self.card["forecasts"][0]["diagnostics"]["assimilation"]["schedule_sha256"] = "b"*64
        result = self.run_fixture()
        self.assertFalse(result["weekly_verified"])
        self.assertEqual(result["teams"], {})

    def test_wrong_attempt(self):
        self.report["run_attempt"] = "2"
        self.assertFalse(self.run_fixture()["weekly_verified"])

    def test_post_cutoff(self):
        self.report["finished_at_utc"] = DAY+"T17:01Z"
        self.assertFalse(self.run_fixture()["weekly_verified"])

    def test_non_sunday_does_not_guess_url(self):
        with patch.object(audit,"urlopen") as request:
            self.assertEqual(audit.capture_inactives("2026-12-21",2026,15,self.folder)["status"],"HOLD")
            request.assert_not_called()

    def test_weekly_edge_around_qb_and_inactive(self):
        raw = article(URL, "OUT: Edge First Name (knee), QB Trevor Lawrence (ankle), Edge Last Name (rib)",
                      "No game status designations")
        rows = audit.decode(raw, "JAX", self.report, URL, DAY+"T16:00Z")
        self.assertEqual([r["position"] for r in rows], ["EDGE", "QB", "EDGE"])
        self.assertEqual(rows[1]["full_name"], "Trevor Lawrence")
        self.assertEqual(audit.inactive_players(article(URL, "Edge First Name", "QB Another"), "JAX")[0]
                         ["position"], "EDGE")
        with self.assertRaises(ValueError):
            audit.decode(raw.replace(b"Edge", b"Unknown"), "JAX", self.report, URL, DAY+"T16:00Z")

    def test_capture_independent_of_native_card(self):
        self.report["scheduled_fixtures"] = [self.card["forecasts"][0]["diagnostics"]["event"]]
        def coverage():
            return audit.capture_coverage(DAY, self.inputs, self.folder, self.report)
        result = coverage()
        self.assertEqual(result["scheduled"], 1)
        self.assertEqual(result["weekly_verified"], 1)
        self.assertFalse(result["injury_inputs_consumed"])
        event = result["events"][KEY]
        self.assertEqual(event["status"], "HOLD")
        self.assertTrue(event["teams"]["JAX"]["scheduled_qb_out"])
        self.assertFalse(event["teams"]["JAX"]["qb_linked"])
        self.assertFalse(event["qb_confirmed"])
        self.report["finished_at_utc"] = START
        self.assertEqual(coverage()["events"][KEY]["reasons"], ["NFL_CAPTURE_AFTER_START"])
        self.report["schedule_sha256"] = "a"*64
        self.assertEqual(coverage()["errors"]["schedule"], "NFL_CAPTURE_SCHEDULE")
        self.assertEqual(coverage()["weekly_verified"], 0)

    def test_capture_census(self):
        fixture = self.card["forecasts"][0]["diagnostics"]["event"]
        for fixtures in ([], [fixture, fixture], [dict(fixture, event_id="wrong")]):
            self.report["scheduled_fixtures"] = fixtures
            result = audit.capture_coverage(DAY, self.inputs, self.folder, self.report)
            self.assertEqual(result["errors"]["schedule"], "NFL_CAPTURE_CENSUS")
            self.assertEqual(result["weekly_verified"], 0)
            self.assertEqual(result["starters_confirmed"], 0)
            self.assertEqual(result["inactive_both_teams"], 0)
