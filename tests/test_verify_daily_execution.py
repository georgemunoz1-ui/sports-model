"""Synthetic offline controls; not a live producer run."""
import json
import tempfile
import unittest
from pathlib import Path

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
        self.assertEqual(r["numeric_products"], {"winner": 1, "margin": 1, "total": 1})
        self.assertEqual(len(r["leagues"]), 8)
        self.assertIn("INDEPENDENT_FULL_SLATE_CENSUS_UNAVAILABLE", r["blockers"])
        self.assertIn("DURABLE_ARCHIVE_UNVERIFIED", r["blockers"])
        self.assertIn("PRODUCER_NOT_SUCCESS", self.run_audit("failure")["blockers"])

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
