"""Empty native CFB cards require source evidence, not a zero-row inference."""
import base64
import copy
import datetime as dt
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from scripts import daily_card_workflow as d
from scripts import daily_cfb_scope as c

PARQUET_TESTS_REQUIRED = bool(importlib.util.find_spec("pyarrow")) or os.environ.get("GITHUB_ACTIONS") == "true"


class EmptyCFBSourceScope(unittest.TestCase):
    DAY = "2026-11-29"
    CLOCK = dt.datetime(2026, 11, 29, 12, 1, tzinfo=dt.timezone.utc)
    CONTEXT = {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1",
               "VALIDATED_ATTEMPT": "1", "GITHUB_SHA": "a" * 40}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, self.CONTEXT, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.rec = self.root / f"evidence-raw-recovery-{self.DAY}-123-1" / self.DAY / "recovery"
        self.op = self.root / f"evidence-raw-operational-{self.DAY}-123-1" / self.DAY / "operational"
        self.rec.mkdir(parents=True)
        self.op.mkdir(parents=True)
        binary = self.rec / "binary/cfb_current.parquet"
        binary.parent.mkdir()
        binary.write_bytes(b"synthetic parquet placeholder; decoder patched in unit tests")
        self.frame = pd.DataFrame([
            self.row(101, "2026-11-28T18:00:00Z"),
            self.row(102, "2026-11-29T03:00:00Z"),
            self.row(103, "2026-12-04T20:00:00Z"),
        ])
        self.rec_report = {"action_authority": False, "source_capture_only": True,
            "created_at_utc": "2026-11-29T12:00:00Z", "sources": [], "binary_sources": [{
                "name": "cfb_current.parquet", "path": "binary/cfb_current.parquet",
                "url": "https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/main/schedules/parquet/cfb_schedules_2026.parquet",
                "status": "CAPTURED", "sha256": d.digest(binary), "expected_sha256": None,
                "retrieved_at_utc": "2026-11-29T11:59:00Z"}]}
        self.op_report = {"action_authority": False, "source_capture_only": True,
            "created_at_utc": "2026-11-29T12:00:00Z", "date": self.DAY,
            "timezone": d.PACIFIC.key, "sources": []}
        for stamp in ("20261128", "20261129", "20261130"):
            body = {"leagues": [{"slug": "college-football", "season": {"year": 2026}}],
                    "events": ([{"id": "101", "date": "2026-11-28T18:00:00Z"}]
                               if stamp == "20261128" else [])}
            raw = json.dumps(body).encode()
            sha = hashlib.sha256(raw).hexdigest()
            path = self.op / "raw" / (sha + ".json")
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(raw)
            url = c.ESPN + "?dates=" + stamp + "&limit=1000"
            self.op_report["sources"].append({"league": "cfb", "kind": "schedule", "url": url,
                "final_url": url, "status": "CAPTURED", "http_status": 200,
                "parse_status": "JSON_PARSED", "requested_at_utc": "2026-11-29T11:59:00Z",
                "retrieved_at_utc": "2026-11-29T11:59:01Z",
                "raw_path": "raw/" + sha + ".json", "raw_sha256": sha})
        self.native = {"native_exit_code": 0, "native_scheduled": 0, "native_forecast_count": 0,
                       "native_incidents": 0, "retained_winner_draws_verified": 0,
                       "verified_event_ids": [], "late_event_ids": [], "missing_pregame_ids": [],
                       "pit_status": "PIT_ORDERED", "card_sha256": "c" * 64}
        self.seal()

    @staticmethod
    def row(eid, date):
        return {"game_id": eid, "season": 2026, "start_date": date,
                "start_time_tbd": False, "completed": False, "home_id": eid + 1000,
                "away_id": eid + 2000, "home_team": "Home " + str(eid),
                "away_team": "Away " + str(eid), "home_division": "fbs", "away_division": "fbs"}

    def seal(self):
        for root, report, kind in ((self.rec, self.rec_report, "recovery"),
                                    (self.op, self.op_report, "operational")):
            (root / "report.json").write_text(json.dumps(report))
            (root / "manifest.json").write_text(json.dumps(d.manifest(root)))
            artifact = root.parent.parent
            receipt = {"schema": "sports.daily_card_stage.v1", "stage": "raw-" + kind,
                "status": "ACQUIRED", "date": self.DAY, "run_id": "123", "run_attempt": "1",
                "code_sha": "a" * 40, "action_authority": False, "bundle": self.DAY + "/" + kind,
                "bundle_manifest_sha256": d.digest(root / "manifest.json"),
                "started_at_utc": "2026-11-29T11:58:00Z", "finished_at_utc": "2026-11-29T12:00:30Z"}
            (artifact / "stage_receipt.json").write_text(json.dumps(receipt))
            (artifact / "stage_manifest.json").write_text(json.dumps(d.manifest(artifact, "stage_manifest.json")))

    def verify(self, **overrides):
        with patch.object(pd, "read_parquet", return_value=self.frame):
            return c.verify_empty_cfb_scope(self.rec, self.op, self.DAY,
                **{"native_result": self.native, "clock": self.CLOCK, **overrides})

    def test_empty_source_scope_keeps_independent_census_false_and_discrepancy(self):
        result = self.verify()
        self.assertEqual(result["status"], c.STATUS)
        self.assertFalse(result["independent_full_slate_census_verified"])
        self.assertEqual(result["espn_scope_status"], "ESPN_SCOPE_LIMITED")
        self.assertEqual(result["native_card_sha256"], "c" * 64)
        self.assertNotIn("card", result)
        previous = result["espn_corroboration"]["adjacent_pacific_date_comparison"][0]
        self.assertEqual(previous["source_fbs_v_fbs_count"], 2)
        self.assertEqual(previous["espn_events_observed"], 1)
        self.assertEqual(previous["source_fbs_ids_not_observed_by_espn"], ["102"])

    def test_aggregate_reads_native_cfb_league_and_refuses_other_leagues(self):
        for index, league in enumerate(("CFB", "cfb", "NFL")):
            with self.subTest(league=league):
                stage = self.root / f"stage-{index}"
                retained = "card/diagnostic_card.json"
                d.write(stage / retained, {"league": league, "card_date": self.DAY,
                                          "scheduled_game_count": 0, "forecasts": []})
                native = {**self.native, "card_sha256": d.digest(stage / retained)}
                census = self.verify(native_result=native)
                census_path = "cfb_scope_census.json"
                d.write(stage / census_path, census)
                receipt = {**native, "stage": "cfb", "status": c.STATUS, "date": self.DAY,
                           "run_id": "123", "run_attempt": "1", "retained_empty_card": retained,
                           "source_scope_census": census_path,
                           "source_scope_census_sha256": d.digest(stage / census_path)}
                if league == "NFL":
                    with self.assertRaisesRegex(ValueError, "EMPTY_FBS_SCOPE_CENSUS"):
                        d.check_stage_status(stage, receipt, d.manifest(stage))
                else:
                    d.check_stage_status(stage, receipt, d.manifest(stage))

    def test_exact_current_runtime_context_is_required(self):
        for key, bad in (("GITHUB_RUN_ID", "124"), ("GITHUB_RUN_ATTEMPT", "2"),
                         ("VALIDATED_ATTEMPT", "2"), ("GITHUB_SHA", "b" * 40), ("GITHUB_SHA", "")):
            with self.subTest(key=key), patch.dict(os.environ, {key: bad}):
                with self.assertRaises(ValueError):
                    self.verify()

    def test_native_failure_or_nonempty_result_cannot_be_excused(self):
        for key, bad in (("native_exit_code", 2), ("native_scheduled", 1),
                         ("native_forecast_count", 1), ("native_incidents", 1),
                         ("late_event_ids", ["x"]), ("missing_pregame_ids", ["x"]),
                         ("pit_status", "UNVERIFIED")):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "NATIVE_EMPTY_CARD_REQUIRED"):
                self.verify(native_result={**self.native, key: bad})

    def test_outer_manifest_tamper_and_missing_original_receipt_are_refused(self):
        artifact = self.rec.parent.parent
        path = artifact / "stage_receipt.json"
        path.write_text(path.read_text() + " ")
        with self.assertRaises(ValueError):
            self.verify()
        self.seal()
        path.unlink()
        with self.assertRaises(ValueError):
            self.verify()

    def test_source_receipt_hash_cannot_be_resealed_away(self):
        self.rec_report["binary_sources"][0]["sha256"] = "f" * 64
        self.seal()
        with self.assertRaisesRegex(ValueError, "CURRENT_SOURCE_HASH"):
            self.verify()

    def test_current_pacific_date_and_six_hour_clocks(self):
        with self.assertRaisesRegex(ValueError, "LIVE_PACIFIC_DATE_REQUIRED"):
            self.verify(clock=self.CLOCK + dt.timedelta(days=1))
        with self.assertRaisesRegex(ValueError, "SOURCE_CLOCK_NOT_FRESH"):
            self.verify(clock=self.CLOCK + dt.timedelta(hours=7))
        self.rec_report["binary_sources"][0]["retrieved_at_utc"] = "2026-11-29T12:02:00Z"
        self.seal()
        with self.assertRaises(ValueError):
            self.verify()

    def test_current_source_row_even_at_next_utc_date_is_refused(self):
        self.frame.loc[0, "start_date"] = "2026-11-30T07:00:00Z"
        with self.assertRaisesRegex(ValueError, "CURRENT_DAY_SOURCE_EVENT_PRESENT"):
            self.verify()

    def test_null_tbd_season_division_and_duplicate_ambiguities(self):
        original = self.frame.copy(deep=True)
        changes = (("start_date", None), ("start_time_tbd", True), ("season", 2025),
                   ("home_division", "unknown"), ("game_id", 102),
                   ("start_date", "not-a-time"), ("start_date", "2026-11-28T20:00:00"))
        for key, bad in changes:
            self.frame = original.copy(deep=True)
            self.frame.loc[0, key] = bad
            with self.subTest(key=key, value=bad), self.assertRaises(ValueError):
                self.verify()

    def test_missing_espn_day_or_bad_http_response_is_refused(self):
        original = copy.deepcopy(self.op_report)
        self.op_report["sources"].pop()
        self.seal()
        with self.assertRaisesRegex(ValueError, "ADJACENT_ESPN_CAPTURE_INCOMPLETE"):
            self.verify()
        self.op_report = original
        self.op_report["sources"][1]["http_status"] = 503
        self.seal()
        with self.assertRaisesRegex(ValueError, "ESPN_CAPTURE_FAILED"):
            self.verify()

    def test_current_day_espn_contradiction_is_refused(self):
        source = self.op_report["sources"][1]
        body = {"leagues": [{"slug": "college-football", "season": {"year": 2026}}],
                "events": [{"id": "999", "date": "2026-11-30T06:00:00Z"}]}
        raw = json.dumps(body).encode()
        sha = hashlib.sha256(raw).hexdigest()
        path = self.op / "raw" / (sha + ".json")
        path.write_bytes(raw)
        source.update(raw_path="raw/" + sha + ".json", raw_sha256=sha)
        self.seal()
        with self.assertRaisesRegex(ValueError, "CURRENT_DAY_ESPN_EVENT_PRESENT"):
            self.verify()

    @unittest.skipUnless(PARQUET_TESTS_REQUIRED, "local Parquet dependency unavailable; hosted test is mandatory")
    def test_real_parquet_reader_roundtrip(self):
        path = self.rec / "binary/cfb_current.parquet"
        self.frame.to_parquet(path, index=False)
        self.rec_report["binary_sources"][0]["sha256"] = d.digest(path)
        self.seal()
        result = c.verify_empty_cfb_scope(self.rec, self.op, self.DAY,
                                        native_result=self.native, clock=self.CLOCK)
        self.assertEqual(result["current_season_source_census"]["rows_verified"], 3)
        self.assertEqual(result["status"], c.STATUS)

    @unittest.skipUnless(PARQUET_TESTS_REQUIRED, "local Parquet dependency unavailable; hosted test is mandatory")
    def test_original_live_parquet_types_and_full_source_census(self):
        """Original bytes, synthetic test wrapper receipts; never a runtime source."""
        fixture = Path(__file__).parent / "fixtures/daily_cfb_scope"
        provenance = json.loads((fixture / "TEST_ONLY_20261129_provenance.json").read_text())
        self.assertEqual(provenance["role"], "TEST_ONLY_NOT_RUNTIME_SOURCE")
        compressed = base64.b64decode((fixture / "TEST_ONLY_20261129_current.parquet.gz.b64").read_bytes())
        self.assertEqual(hashlib.sha256(compressed).hexdigest(), provenance["gzip_sha256"])
        payload = gzip.decompress(compressed)
        self.assertEqual(len(payload), 70287)
        self.assertEqual(hashlib.sha256(payload).hexdigest(),
                         "511dd896ad8d1e1bf8fef838310a2434ea8c0ce88bcfdf3135bc4daf70fefc98")
        path = self.rec / "binary/cfb_current.parquet"
        path.write_bytes(payload)
        actual = pd.read_parquet(path)
        records = actual.to_dict(orient="records")
        self.assertEqual(len(records), 897)
        for row in records:
            for field in ("game_id", "season", "home_id", "away_id"):
                self.assertIs(type(row[field]), int, field)
            for field in ("completed", "start_time_tbd"):
                self.assertIs(type(row[field]), bool, field)
        self.rec_report["binary_sources"][0]["sha256"] = d.digest(path)
        self.seal()
        result = c.verify_empty_cfb_scope(self.rec, self.op, self.DAY,
                                        native_result=self.native, clock=self.CLOCK)
        self.assertEqual(result["status"], c.STATUS)
        census = result["current_season_source_census"]
        self.assertEqual(census["rows_verified"], 897)
        self.assertEqual(census["fbs_v_fbs_rows"], 770)
        self.assertEqual(census["outside_fbs_pair_rows"], 127)
        self.assertEqual(census["current_day_all_source_rows"], 0)
        self.assertFalse(result["independent_full_slate_census_verified"])
        print("ORIGINAL_CFB_PARQUET_PYARROW_REPLAY_PASS rows=897 fbs_pairs=770 target_day=0")


if __name__ == "__main__":
    unittest.main()
