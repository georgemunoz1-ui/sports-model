"""Isolated admission checks. No forecasts, simulations, rankings or cards are generated."""
import copy
import hashlib
import json
import subprocess
from zipfile import ZipFile
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import card_admission as gate, hosted_card_smoke as hosted, nfl_official_status as official
from scripts import ranking_approvals as approvals


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.event = dict(event_id="2026_13_LAC_TB", home_team="TB", away_team="LAC", week=13, season=2026,
                          gameday="2026-12-06", start_time_utc="2026-12-06T21:00:00Z")
        self.cutoff = "2026-12-06T20:00:00Z"
        self.issued = "2026-12-06T18:30:00Z"
        self.url = "https://www.nfl.com/news/nfl-week-13-injury-report-2026-season"
        self.packet = {"base": {"season": 2026, "week": 13}, "context": {"personnel": {"state": {}}}}
        self.section = "<h3>CHARGERS</h3><ul><li>OUT: RB Fixture Visitor (knee)</li></ul>" \
                       "<h3>BUCCANEERS</h3><ul><li>QUESTIONABLE: WR Fixture Home (foot)</li></ul>"

    def source(self, sections=None, issued=None, **overrides):
        raw = (f'<link rel="canonical" href="{self.url}"><time dateTime="{issued or self.issued}"></time>'
               + (self.section if sections is None else sections)).encode()
        receipt = dict(url=self.url, status=200, sha256=hashlib.sha256(raw).hexdigest(),
                       start_utc="2026-12-06T18:59:59Z", fetched_utc="2026-12-06T19:00:00Z")
        receipt.update(overrides)
        return {"source": official.retain(self.root, raw),
                "receipt": official.retain(self.root, json.dumps(receipt).encode())}

    def ingest(self, descriptor=None):
        return official.bind_weekly_report(descriptor or self.source(), self.root, self.root / "evidence",
                                          self.event, self.packet, self.cutoff, gate.COMBINED)

    def test_official_report_reaches_personnel_input(self):
        prepared, trace = self.ingest()
        received = prepared["personnel"]["state"]["injury_observations"]
        self.assertEqual([(p["team"], p["game_status"]) for p in received], [("LAC", "OUT"), ("TB", "QUESTIONABLE")])
        self.assertEqual(len(trace["teams"]), 2)
        self.assertEqual(self.packet["context"]["personnel"]["state"], {})
        self.assertFalse(list(self.root.rglob("diagnostic_card*")))

    def test_reject_missing_team_section(self):
        with self.assertRaisesRegex(ValueError, "NFL_OFFICIAL_TEAM_SECTION"):
            self.ingest(self.source(self.section.split("<h3>BUCCANEERS")[0]))

    def test_affirmative_empty_is_preserved_but_not_misfed_to_the_fit(self):
        body = self.section.replace("QUESTIONABLE: WR Fixture Home (foot)", "No game status designations.")
        with self.assertRaisesRegex(ValueError, "NFL_AFFIRMATIVE_EMPTY_FITTED_ADAPTER_REQUIRED:TB"):
            self.ingest(self.source(sections=body))
        records = [json.loads(p.read_bytes()) for p in (self.root / "evidence/availability").iterdir()
                   if p.read_bytes().startswith(b"{")]
        groups = {r["team"]:r for r in records if "affirmative_no_designations" in r}
        self.assertEqual(set(groups), {"LAC", "TB"})
        self.assertEqual(groups["TB"]["players"], [])
        self.assertTrue(groups["TB"]["affirmative_no_designations"])
        self.assertFalse(groups["LAC"]["affirmative_no_designations"])

    def test_reject_foreign_source(self):
        with self.assertRaisesRegex(ValueError, "NFL_OFFICIAL_GAME_WEEK"):
            self.ingest(self.source(url="https://example.org/elsewhere"))

    def test_reject_old_edition_new_download(self):
        with self.assertRaisesRegex(ValueError, "NFL_REPORT_EDITION_STALE"):
            self.ingest(self.source(issued="2026-12-03T19:00:00Z"))

    def test_edition_fresh_at_cutoff_expires_at_kickoff(self):
        self.ingest(self.source(issued="2026-12-05T21:00:00Z"))
        with self.assertRaisesRegex(ValueError, "NFL_REPORT_EDITION_STALE"):
            self.ingest(self.source(issued="2026-12-05T20:59:59Z"))

    def test_reject_future_fetch(self):
        with self.assertRaisesRegex(ValueError, "REPORT_STALE_OR_FUTURE"):
            self.ingest(self.source(fetched_utc="2026-12-06T20:05:00Z"))

    def test_reject_unsuccessful_fetch_and_reused_hash(self):
        for fields in ({"status": 404}, {"sha256": "a"*64}):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "REPORT_CAPTURE_RECEIPT"):
                self.ingest(self.source(**fields))

    def test_reject_expired_capture(self):
        with self.assertRaisesRegex(ValueError, "REPORT_STALE_OR_FUTURE"):
            self.ingest(self.source(issued="2026-12-06T12:00:00Z", start_utc="2026-12-06T12:00:00Z",
                                    fetched_utc="2026-12-06T12:00:01Z"))

    def test_reject_rewritten_normalized_bytes(self):
        _, trace = self.ingest()
        p = self.root / "evidence" / trace["teams"][0]["normalized"]["path"]
        p.write_bytes(b"[]")
        with self.assertRaisesRegex(ValueError, "SOURCE_DIGEST"):
            gate.verify_observations(dict(self.event, model_id=gate.COMBINED), trace, self.root / "evidence")

    def test_reject_duplicate_team_and_unsupported_merge(self):
        _, trace = self.ingest()
        trace["teams"][1] = copy.deepcopy(trace["teams"][0])
        with self.assertRaisesRegex(ValueError, "REPORT_TEAM"):
            gate.verify_observations(dict(self.event, model_id=gate.COMBINED), trace, self.root / "evidence")
        self.packet["context"]["personnel"]["state"]["reserve_absences"] = [{"status": "SUSPENDED"}]
        with self.assertRaisesRegex(ValueError, "COMPOSITE_OFFICIAL_REPORT_ADAPTER_REQUIRED"):
            self.ingest()

    def test_reject_unbound_nfl_point_distribution_and_contract(self):
        for row, review in (({"projected_total": 45}, {}), ({}, {"products": {"total": {}}}),
                            ({}, {"contracts": [{"snapshot": {"product": "total"}}]})):
            with self.subTest(review=review), self.assertRaisesRegex(ValueError, "MISSING_AVAILABILITY_EXECUTION"):
                gate.input_gate("nfl", row, review, self.root, True)
        gate.input_gate("nfl", {"projected_total": None}, {}, self.root, True)
        gate.input_gate("nfl", {"projected_total": "UNSUPPORTED_BY_TIER"}, {}, self.root, True)

    def test_registered_primary_fails_with_decorative_availability(self):
        for league in ("nba", "nhl"):
            card = {"league": league, "forecasts": [{"forecast_status": "FORECAST_GENERATED",
                "model_id": "renamed", "availability_execution": {"consumed": True}}]}
            with self.subTest(league=league), self.assertRaisesRegex(ValueError, "CONSUMING_PRIMARY_REQUIRED"):
                gate.prewrite(card, self.root)

    def test_disagreement_and_unavailable_margin(self):
        row = dict(home_team="H", away_team="A", model_winner="H", model_p=.58,
                   projected_home_points=99, projected_away_points=102)
        self.assertIn("DISAGREEMENT", gate.score_comparison("nba", row, True))
        self.assertIn("H (ML authority)", gate.score_comparison("nba", row, True))
        del row["projected_home_points"], row["projected_away_points"]
        self.assertIn("unavailable", gate.score_comparison("nba", dict(row, projected_margin=3), True))

    def test_cannot_grade_pregame(self):
        for key in ("log_loss_sim", "graded_at_utc", "brier_normal_margin_candidate", "brier_sim"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "PREGAME_CARD_CONTAINS_RESULT"):
                gate.reject_graded_pregame({"grading": {key: 0}})

    def test_local_environment_refuses_hosted_proof(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaisesRegex(ValueError, "HOSTED_RUN_REQUIRED"):
            hosted.hosted_identity("daily-card")

    def test_two_reviewers_no_authority(self):
        ranking = {"purpose":"WAGERING", "slate":"fixture", "rankings":["fixture"],
                   "input_sha256":"0"*64,"run_sha256":"1"*64,"model_sha256":"2"*64}
        with self.assertRaisesRegex(ValueError, "TWO_VERIFIED_REVIEWERS_REQUIRED"):
            approvals.check_reviews(ranking, [])
        with self.assertRaisesRegex(ValueError, "UNENROLLED_OR_DUPLICATE_REVIEWER"):
            approvals.check_reviews(ranking, [{"reviewer":"unregistered"}])
        with patch.object(approvals, "check_reviews", return_value=["one","two"]):
            with self.assertRaisesRegex(ValueError, "WAGERING_AUTHORITY_OFF"):
                approvals.research_only({"wagering_rankings": ranking})

    def test_registration_refuses_before_writer_mutation(self):
        from scripts import canonical_forecasts as canonical

        for league in ("NBA", "NHL"):
            specimen = {"league":league,"forecasts":[{"forecast_status":"FORECAST_GENERATED"}]}
            with self.subTest(league=league), patch.object(Path, "read_text", return_value=json.dumps(specimen)), \
                    patch.object(canonical, "digest", return_value="f"*64), \
                    patch.object(canonical, "card_rows", return_value=[("unregistered", {})]), \
                    patch.object(canonical, "atomic_json") as write, patch.object(canonical, "validate_draws") as draws:
                with self.assertRaisesRegex(ValueError, "CONSUMING_PRIMARY_REQUIRED"):
                    canonical.register(self.root / "fixture", self.root / "registry", 1, {})
                write.assert_not_called()
                draws.assert_not_called()

    def test_remote_readback_requires_exact_files_and_bytes(self):
        candidate = self.root / "candidate"
        candidate.mkdir()
        (candidate / "probe").write_bytes(b"aaa")
        path = self.root / "sample.zip"
        for contents, expected in (({"probe": b"aaa"}, None), ({"probe": b"bbb"}, "DIGEST"),
                                   ({"renamed": b"aaa"}, "CENSUS")):
            with self.subTest(expected=expected), ZipFile(path, "w") as z:
                for name, item in contents.items():
                    z.writestr(name, item)
            if expected is None:
                self.assertEqual(hosted.verify_zip(path, candidate), 1)
            else:
                with self.assertRaisesRegex(ValueError, expected):
                    hosted.verify_zip(path, candidate)

    def test_reviews_bind_exact_digest_and_distinct_keys(self):
        sample = dict(purpose="WAGERING", slate="fixture", rankings=["fixture"], input_sha256="f"*64,
                      run_sha256="a"*64, model_sha256="b"*64)
        keys, reviews = {}, []
        statement = self.root / "statement"
        statement.write_bytes(approvals.approval_statement(sample))
        for reviewer in ("first", "second"):
            private = self.root / reviewer
            subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private)], check=True)
            keys[reviewer] = subprocess.check_output(["openssl", "pkey", "-in", str(private), "-pubout"]).decode()
            signature = subprocess.check_output(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(private),
                                                 "-in", str(statement)])
            reviews.append({"reviewer": reviewer, "signature_hex": signature.hex()})
        with patch.dict(approvals.TRUSTED_REVIEWERS, keys):
            self.assertEqual(approvals.check_reviews(sample, reviews), ["first", "second"])
            with self.assertRaisesRegex(ValueError, "UNVERIFIED_REVIEW_SIGNATURE"):
                approvals.check_reviews(dict(sample, input_sha256="3"*64), reviews)
            with self.assertRaisesRegex(ValueError, "DUPLICATE_REVIEWER"):
                approvals.check_reviews(sample, [reviews[0], reviews[0]])
            with patch.dict(approvals.TRUSTED_REVIEWERS, {"second": keys["first"]}), self.assertRaisesRegex(
                    ValueError, "DISTINCT_REVIEWER_KEYS_REQUIRED"):
                approvals.check_reviews(sample, reviews)

    def test_registration_changed_candidate_cannot_inherit_historical_status(self):
        from scripts import canonical_forecasts as canonical
        registry = self.root / "registry"
        registry.mkdir()
        (registry / "registry.json").write_text(json.dumps({"forecasts":{"existing":{
            "card_sha256":"a"*64, "run_id":8, "registered_at_utc":"2026-12-06T19:00:00Z"}}}))
        path = self.root / "candidate"
        read_text = Path.read_text

        def read(document, *args, **kwargs):
            if document == path:
                return json.dumps({"league":"NBA","forecasts":[{"forecast_status":"FORECAST_GENERATED"}]})
            return read_text(document, *args, **kwargs)

        with patch.object(Path, "read_text", read), patch.object(canonical, "digest", return_value="b"*64), \
                patch.object(canonical, "card_rows", return_value=[("existing", {})]), \
                patch.object(canonical, "atomic_json") as writer:
            with self.assertRaisesRegex(ValueError, "CONSUMING_PRIMARY_REQUIRED"):
                canonical.register(path, registry, 9, {})
            writer.assert_not_called()
