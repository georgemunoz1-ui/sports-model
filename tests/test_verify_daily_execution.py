"""Synthetic offline controls; not a live producer run."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import verify_daily_execution as audit

DAY = "2026-12-01"
RUN, ATTEMPT, SOURCE = "123", "1", "a" * 40
SUFFIX = "-" + DAY + "-" + RUN + "-" + ATTEMPT


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def manifest(root, name="manifest.json"):
    write(root / name, {str(p.relative_to(root)): audit.sha(p)
                        for p in root.rglob("*") if p.is_file() and p != root / name})


class ExecutionAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.agg = self.root / ("daily-card" + SUFFIX)
        self.stage = self.root / ("evidence-nba" + SUFFIX)

    def fixture(self, *, distributions="", draw_count=100000, status="VERIFIED_NATIVE_OUTPUT"):
        row = {"event_id": "nba:1", "forecast_status": "FORECAST_GENERATED"}
        card = self.stage / "card/diagnostic_card.json"
        write(card, {"forecasts": [row]})
        receipt = {"schema": "sports.daily_card_stage.v1", "stage": "nba", "date": DAY,
                   "run_id": RUN, "run_attempt": ATTEMPT, "code_sha": SOURCE,
                   "action_authority": False, "official_units": 0, "qualification": "NO_PICK",
                   "status": status, "native_scheduled": 1, "native_forecast_count": 1,
                   "verified_event_ids": ["nba:1"], "retained_winner_draws_verified": draw_count,
                   "card": "card/diagnostic_card.json", "card_sha256": audit.sha(card)}
        write(self.stage / "stage_receipt.json", receipt)
        manifest(self.stage, "stage_manifest.json")
        write(self.agg / "native/nba/diagnostic_card.json", {"forecasts": [row]})
        write(self.agg / "board.json", [{"league": "nba", "event_id": "nba:1",
              "verified_pregame": True, "winner": "HOME", "winner_probability": .6,
              "available_distributions": distributions, "projected_total": 220,
              "projected_winner_margin": 5, "qualification": "NO_PICK"}])
        write(self.agg / "report.json", {"date": DAY, "action_authority": False,
              "official_units": 0, "qualification": "NO_PICK", "board_rows": 1,
              "status": "NATIVE_EVIDENCE_AVAILABLE_FULL_SLATE_NOT_CERTIFIED",
              "full_slate_certified": False, "durable_archive_verified": False,
              "stage_results": {"nba": {"stage_manifest_sha256": audit.sha(self.stage / "stage_manifest.json")}}})
        manifest(self.agg)

    def run_audit(self, conclusion="success"):
        result = audit.audit(self.root, RUN, ATTEMPT, SOURCE, conclusion)
        self.assertFalse(result["completion_allowed"])
        self.assertFalse(result["action_authority"])
        self.assertEqual(result["official_units"], 0)
        return result

    def frozen_nba_draws(self):
        from pipelines.cards.adapters import nba
        from semantic_identity_fixtures import package

        self.fixture()
        package_data = package("nba")
        event = package_data["events"][0]
        event.update(event_id="NBA:1", slate_date=DAY, start_time_utc="2026-12-02T03:00:00Z")
        clock = DAY + "T16:04:00Z"
        package_data.update(captured_at_utc=clock, covered_dates=[DAY])
        package_data["source_fetches"][0]["fetched_at_utc"] = clock
        package_dir, card_dir = self.stage / "packages", self.stage / "card"
        package_path = package_dir / "nba/package.json"
        write(package_path, package_data)
        with patch.dict(os.environ, {"SPORTS_RESEARCH_PACKAGE_DIR": str(package_dir),
                                     "SPORTS_RESEARCH_DRAW_OUTPUT": str(card_dir / "draws"),
                                     "SPORTS_INITIAL_BASELINES": "1"}):
            context = nba.build_context([event], clock)
            row = audit.stochastic.forecast_with_identity(nba, event, context, audit.DRAWS,
                                                        semantics=audit.stochastic.SEMANTIC)
        row.update(event, forecast_status="FORECAST_GENERATED")
        card = {"as_of_utc": clock, "generated_at_utc": DAY + "T16:05:00Z", "forecasts": [row]}
        path = card_dir / "diagnostic_card.json"
        write(path, card)
        write(self.agg / "native/nba/diagnostic_card.json", card)
        receipt = audit.read(self.stage / "stage_receipt.json")
        write(self.stage / "stage_receipt.json", dict(receipt, verified_event_ids=[event["event_id"]],
              package_sha256=audit.sha(package_path), card_sha256=audit.sha(path)))
        board = audit.read(self.agg / "board.json")
        board[0].update(event_id=event["event_id"], home=event["home_team"], away=event["away_team"],
                        start_utc=event["start_time_utc"], model_id=row["model_id"],
                        winner=row["model_winner"], winner_probability=row["model_p"],
                        simulated_winner_probability=row["sim_p"])
        write(self.agg / "board.json", board)
        self.rehash_stage()
        return Path(row["simulation"]["draw_directory"])

    def rehash_stage(self):
        manifest(self.stage, "stage_manifest.json")
        report = audit.read(self.agg / "report.json")
        report["stage_results"]["nba"]["stage_manifest_sha256"] = audit.sha(self.stage / "stage_manifest.json")
        write(self.agg / "report.json", report)
        manifest(self.agg)

    def test_independent_winner_replay_uses_real_adapter_and_checks_serialized_bytes(self):
        folder = self.frozen_nba_draws()
        entry = self.run_audit()["leagues"]["nba"]
        result = entry["winner_draw_replay"]["NBA:1"]
        self.assertEqual(result["count"], audit.DRAWS)
        self.assertEqual(result["npy_sha256"], audit.sha(folder / "winner_draws.npy"))
        self.assertEqual(entry["unreplayed_products"], ["margin", "total"])
        # Change just the file encoding; numeric values and producer checksums of
        # the raw draws remain intact. Re-seal all containers so replay decides.
        path = folder / "winner_draws.npy"
        path.write_bytes(path.read_bytes() + b"trailing")
        manifest(folder)
        self.rehash_stage()
        entry = self.run_audit()["leagues"]["nba"]
        self.assertEqual(entry["winner_draw_replay"], {})
        self.assertIn("WINNER_REPLAY_UNVERIFIED:NBA:1:WINNER_ARRAY_BYTES", entry["blockers"])

    def test_replay_refuses_unbound_package_or_board_identity(self):
        self.frozen_nba_draws()
        board_path = self.agg / "board.json"
        board = audit.read(board_path)
        board[0]["home"], board[0]["away"] = board[0]["away"], board[0]["home"]
        write(board_path, board)
        manifest(self.agg)
        entry = self.run_audit()["leagues"]["nba"]
        self.assertEqual(entry["winner_draw_replay"], {})
        self.assertIn("WINNER_REPLAY_UNVERIFIED:NBA:1:WINNER_BOARD_BINDING", entry["blockers"])
        receipt_path = self.stage / "stage_receipt.json"
        receipt = audit.read(receipt_path)
        write(receipt_path, dict(receipt, package_sha256="0" * 64))
        self.rehash_stage()
        self.assertIn("WINNER_REPLAY_PACKAGE_UNVERIFIED:WINNER_PACKAGE_HASH",
                      self.run_audit()["leagues"]["nba"]["blockers"])

    def test_replay_refuses_changed_probability_seed_and_feature_values(self):
        folder = self.frozen_nba_draws()
        directory = self.stage / "card"
        card = audit.read(directory / "diagnostic_card.json")
        package_path = self.stage / "packages/nba/package.json"
        package = audit.read(package_path)
        row = card["forecasts"][0]
        for field, key, expected in (("diagnostics", "home_win", "WINNER_FITTED_PROBABILITY"),
                                     ("binary", "seed", "WINNER_SAMPLER_RECEIPT")):
            with self.subTest(field=field):
                target = row[field] if field == "diagnostics" else row["simulation"][field]
                with patch.dict(target, {key: 0}):
                    with self.assertRaisesRegex(ValueError, expected):
                        audit.replay_binary_winner(directory, card, "nba", row, package, audit.sha(package_path))
        numeric = folder / "numeric_inputs.json"
        payload = audit.read(numeric)
        payload["features"]["home_for"] += 1
        write(numeric, payload)
        manifest(folder)
        with self.assertRaisesRegex(ValueError, "WINNER_FITTED_INPUTS_MISMATCH"):
            audit.replay_binary_winner(directory, card, "nba", row, package, audit.sha(package_path))

    def schedule_fixture(self, *, stale_nba=False, omit_nba=False, mismatch=False, swap=False,
                         bad_binding=False, wrong_attempt=False, wrong_payload=False,
                         filtered_query=False, source_tamper=False):
        self.fixture()
        op = self.root / ("evidence-raw-operational" + SUFFIX)
        raw = op / DAY / "operational"
        report = audit.read(self.agg / "report.json")
        stage_receipt = audit.read(self.stage / "stage_receipt.json")
        clock = DAY + "T17:00:00Z"
        final, sources = [], []
        for league in ("nba", "nhl"):
            eid, start = f"{league.upper()}:1", "2026-12-02T03:00:00Z"
            stage = self.root / (f"evidence-{league}" + SUFFIX)
            row = {"league": league, "event_id": eid, "away": "Visitor", "home": "Host",
                   "start_utc": start, "qualification": "NO_PICK", "verified_pregame": True,
                   "winner_probability": .6, "winner": "Host", "available_distributions": "margin, total"}
            if league == "nba" and swap:
                row["away"], row["home"] = row["home"], row["away"]
            final.append(row)
            card = {"forecasts": [{"event_id": eid, "forecast_status": "FORECAST_GENERATED"}]}
            write(stage / "card/diagnostic_card.json", card)
            write(self.agg / "native" / league / "diagnostic_card.json", card)
            write(stage / "stage_receipt.json",
                  dict(stage_receipt, stage=league, verified_event_ids=[eid], started_at_utc=clock,
                       card_sha256=audit.sha(stage / "card/diagnostic_card.json")))
            manifest(stage, "stage_manifest.json")
            report["stage_results"][league] = {"stage_manifest_sha256": audit.sha(stage / "stage_manifest.json")}
            for stamp in ("20261130", "20261201", "20261202"):
                if league == "nba" and omit_nba and stamp == "20261130":
                    continue
                teams = [{"homeAway": side, "team": {"displayName": team}}
                         for side, team in (("away", "Visitor"), ("home", "Host"))]
                event = {"date": start, "id": "2" if mismatch and league == "nba" else "1",
                         "competitions": [{"competitors": teams}]}
                league_meta = {"slug": league, "id": audit.PROVIDER_LEAGUES[league]}
                if wrong_payload and league == "nba":
                    league_meta["slug"] = "wnba"
                payload = {"leagues": [league_meta], "events": [event] if stamp == "20261202" else []}
                dest = raw / f"{league}/{stamp}.json"
                write(dest, payload)
                stamp_utc = DAY + ("T09:01:00Z" if stale_nba and league == "nba" else "T16:01:00Z")
                sources.append({"league": league, "kind": "schedule", "status": "CAPTURED", "http_status": 200,
                                "url": f"{audit.SCHEDULE_BASE}{audit.ROUTES[league]}/scoreboard?dates={stamp}&limit=1000",
                                "requested_at_utc": stamp_utc, "retrieved_at_utc": stamp_utc,
                                "raw_path": str(dest.relative_to(raw)), "raw_sha256": audit.sha(dest)})
        if filtered_query:
            sources[0]["url"] += "&groups=1"
        if source_tamper:
            write(raw / sources[0]["raw_path"], {"leagues": [], "events": []})
        write(raw / "report.json", {"date": DAY, "timezone": "America/Los_Angeles", "action_authority": False,
                                    "sources": sources})
        manifest(raw)
        write(op / "stage_receipt.json", dict(stage_receipt, stage="raw-operational", status="ACQUIRED",
              run_attempt="99" if wrong_attempt else ATTEMPT, started_at_utc=DAY + "T09:00:00Z",
              finished_at_utc=DAY + "T16:05:00Z", bundle=f"{DAY}/operational",
              bundle_manifest_sha256=audit.sha(raw / "manifest.json")))
        manifest(op, "stage_manifest.json")
        report["stage_results"]["raw-operational"] = {"stage_manifest_sha256":
            "0" * 64 if bad_binding else audit.sha(op / "stage_manifest.json")}
        write(self.agg / "board.json", final)
        write(self.agg / "report.json", dict(report, board_rows=len(final), full_slate_certified=True))
        manifest(self.agg)

    def test_raw_provider_census_matches_ids_teams_and_pacific_day(self):
        self.schedule_fixture()
        result = self.run_audit()
        self.assertIn("INDEPENDENT_FULL_SLATE_CENSUS_UNAVAILABLE", result["blockers"])
        for league in ("nba", "nhl"):
            census = result["leagues"][league]["provider_schedule_census"]
            self.assertEqual(census["status"], "MATCHED")
            self.assertEqual(census["provider_event_ids"], [league.upper() + ":1"])
            self.assertEqual(len(census["requests"]), 3)

    def test_stale_missing_or_wrong_provider_evidence_isolated(self):
        for option, reason in (("stale_nba", "SOURCE_NOT_AVAILABLE_AND_CURRENT_AT_CUTOFF"),
                               ("omit_nba", "ADJACENT_SCHEDULE_CAPTURE_INCOMPLETE"),
                               ("wrong_payload", "SCHEDULE_PAYLOAD_SCOPE"),
                               ("filtered_query", "SCHEDULE_REQUEST_IDENTITY"),
                               ("source_tamper", "SOURCE_RAW_DIGEST_MISMATCH")):
            with self.subTest(option=option):
                self.schedule_fixture(**{option: True})
                result = self.run_audit()
                nba = result["leagues"]["nba"]
                self.assertEqual(nba["provider_schedule_census"], {"status": "UNVERIFIED", "reason": reason})
                self.assertIn("PROVIDER_SCHEDULE_UNVERIFIED", nba["blockers"])
                self.assertEqual(result["leagues"]["nhl"]["provider_schedule_census"]["status"], "MATCHED")

    def test_equal_counts_do_not_hide_missing_or_swapped_identity(self):
        self.schedule_fixture(mismatch=True)
        census = self.run_audit()["leagues"]["nba"]["provider_schedule_census"]
        self.assertEqual(census["status"], "MISMATCH")
        self.assertEqual(census["missing_from_board"], ["NBA:2"])
        self.assertEqual(census["absent_from_provider"], ["NBA:1"])
        self.schedule_fixture(swap=True)
        census = self.run_audit()["leagues"]["nba"]["provider_schedule_census"]
        self.assertEqual(census["status"], "MISMATCH")
        self.assertEqual(census["identity_conflicts"], ["NBA:1"])

    def test_wrong_attempt_or_aggregate_hash_is_unverified(self):
        for option, reason in (("wrong_attempt", "OPERATIONAL_STAGE_IDENTITY"),
                               ("bad_binding", "OPERATIONAL_AGGREGATE_STAGE_BINDING")):
            with self.subTest(option=option):
                self.schedule_fixture(**{option: True})
                self.assertEqual(self.run_audit()["operational_source"], {"status": "UNVERIFIED", "reason": reason})

    def test_missing_aggregate_is_not_success(self):
        self.assertIn("MISSING_OR_AMBIGUOUS_AGGREGATE", self.run_audit()["blockers"])

    def test_winner_only_is_not_three_market(self):
        self.fixture()
        result = self.run_audit()
        self.assertEqual(result["leagues"]["nba"]["numeric_products"], {"winner": 1, "margin": 0, "total": 0})
        self.assertIn("nba:PRODUCT_COVERAGE_MARGIN", result["blockers"])
        self.assertIn("nba:PRODUCT_COVERAGE_TOTAL", result["blockers"])

    def test_draw_count_and_partial_stage(self):
        self.fixture(draw_count=0, status="PARTIAL_NATIVE_OUTPUT")
        result = self.run_audit()
        self.assertIn("nba:PRODUCER_DRAW_COUNT_NOT_RECONCILED", result["blockers"])
        self.assertIn("nba:NATIVE_SCOPE_PARTIAL", result["blockers"])

    def test_aggregate_tamper(self):
        self.fixture()
        (self.agg / "board.json").write_text("[]")
        self.assertTrue(any(x.startswith("AGGREGATE_INVALID") for x in self.run_audit()["blockers"]))

    def test_stage_tamper(self):
        self.fixture()
        (self.stage / "card/diagnostic_card.json").write_text("{}")
        self.assertTrue(any(x.startswith("nba:STAGE_UNVERIFIED") for x in self.run_audit()["blockers"]))

    def test_success_flag_does_not_clear_missing_leagues(self):
        self.fixture(distributions="margin, total")
        r = self.run_audit()
        self.assertEqual(r["numeric_products"], {"winner": 1, "margin": 0, "total": 0})
        self.assertIn("nba:RETAINED_REVIEW_UNAVAILABLE", r["blockers"])
        self.assertEqual(len(r["leagues"]), 8)
        self.assertIn("INDEPENDENT_FULL_SLATE_CENSUS_UNAVAILABLE", r["blockers"])
        self.assertIn("DURABLE_ARCHIVE_UNVERIFIED", r["blockers"])
        self.assertIn("PRODUCER_NOT_SUCCESS", self.run_audit("failure")["blockers"])

    def test_frozen_sidecar_is_checked_independently_of_both_board_formats(self):
        self.fixture()
        start, cutoff = DAY + "T23:00:00Z", DAY + "T12:00:00Z"
        parent = {"event_id": "nba:1", "start_time_utc": start, "forecast_status": "FORECAST_GENERATED",
                  "home_team": "H", "away_team": "A", "model_id": "test-only"}
        card = {"forecasts": [parent], "as_of_utc": cutoff, "generated_at_utc": cutoff}
        simple = audit.discrete.make_distribution([-1, 1], [.4, .6], league="nba", product="margin",
            settlement="FULL_GAME_OT", model_id="test-margin", provenance={"event_id": "nba:1", "cutoff": cutoff})
        review_row = {"event_id": "nba:1", "start": start, "home": "H", "away": "A", "model_id": "test-only",
                      "status": "FORECAST_GENERATED", "timing": "PRE_START",
                      "parent_row_sha256": audit.discrete.digest(parent), "products": {"margin": simple}}
        review = {"schema": "sports.cross_league_forecast_review.v1", "league": "nba", "phase": "pregame",
                  "research_only": True, "prospective_grade_eligible": False, "action_authority": False,
                  "created_at_utc": cutoff, "parent_card_sha256": audit.discrete.digest(card), "rows": [review_row]}
        stage_card = self.stage / "card/diagnostic_card.json"
        copy_card = self.agg / "native/nba/diagnostic_card.json"
        for path in (stage_card, copy_card):
            write(path, card)
        receipt = audit.read(self.stage / "stage_receipt.json")
        write(self.stage / "stage_receipt.json", dict(receipt, card_sha256=audit.sha(stage_card)))

        def inspect(stage_review, aggregate_review, typed):
            write(stage_card.with_name("forecast_review.json"), stage_review)
            write(copy_card.with_name("forecast_review.json"), aggregate_review)
            manifest(self.stage, "stage_manifest.json")
            report = audit.read(self.agg / "report.json")
            report["stage_results"]["nba"]["stage_manifest_sha256"] = audit.sha(self.stage / "stage_manifest.json")
            write(self.agg / "report.json", report)
            board = audit.read(self.agg / "board.json")
            board[0].pop("available_distributions", None)
            if typed:
                board[0]["margin_product_status"] = board[0]["total_product_status"] = "POINT_FORECAST_ONLY"
            else:
                board[0]["available_distributions"] = "margin, total"
            write(self.agg / "board.json", board)
            manifest(self.agg)
            return self.run_audit()["leagues"]["nba"]

        for typed in (False, True):
            result = inspect(review, review, typed)
            self.assertEqual(result["numeric_products"], {"winner": 1, "margin": 1, "total": 0})
            self.assertEqual(result["retained_research_laws"], {"nba:1": {"margin": simple["distribution_sha256"]}})
            self.assertEqual(result["typed_product_admission"], "NOT_ASSESSED_BY_THIS_AUDIT")
        for changed in (dict(review, created_at_utc=start), dict(review, parent_card_sha256="0"*64),
                        dict(review, rows=[dict(review_row, parent_row_sha256="0"*64)]),
                        dict(review, rows=[dict(review_row, products={"margin": dict(simple, masses=[.1, .9])})]),
                        dict(review, rows=[review_row, review_row])):
            self.assertEqual(inspect(changed, changed, True)["numeric_products"]["margin"], 0)
        self.assertIn("RETAINED_REVIEW_INVALID:REVIEW_ARCHIVE_MISMATCH",
                      inspect(review, dict(review, rows=[]), True)["blockers"])

    def test_wrong_attempt_not_reused(self):
        self.fixture()
        r = audit.audit(self.root, RUN, "2", SOURCE, "success")
        self.assertIn("MISSING_OR_AMBIGUOUS_AGGREGATE", r["blockers"])

    def test_duplicate_board_is_rejected_even_with_valid_manifest(self):
        self.fixture()
        rows = audit.read(self.agg / "board.json")
        write(self.agg / "board.json", rows + rows)
        report = audit.read(self.agg / "report.json")
        report["board_rows"] = 2
        write(self.agg / "report.json", report)
        manifest(self.agg)
        self.assertIn("AGGREGATE_INVALID:DUPLICATE_NATIVE_BOARD_EVENT", self.run_audit()["blockers"])


if __name__ == "__main__":
    unittest.main()
