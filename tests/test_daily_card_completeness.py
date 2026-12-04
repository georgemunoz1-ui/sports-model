"""Completeness regressions: these fixtures are not sports forecasts."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.daily_card_completeness import assess_card


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def fixture():
    law = "FULL_GAME_INCLUDING_OVERTIME"
    row = dict(event_id="CBB:1", home_team="Home", away_team="Away", model_id="TEST_ONLY.cbb",
               forecast_status="FORECAST_GENERATED", start_time_utc="2026-12-04T23:00:00Z",
               p_home_win=.7, p_home_win_sim=.7, settlement=law,
               distributions={"margin": {"support": [-2, 3], "masses": [.3, .7]},
                              "total": {"support": [140, 150], "masses": [.3, .7]}})
    card = dict(league="CBB", date="2026-12-04", scheduled=1, as_of_utc="2026-12-04T20:00:00Z",
                generated_at_utc="2026-12-04T20:01:00Z", forecasts=[row])
    rr = dict(event_id=row["event_id"], start=row["start_time_utc"], home="Home", away="Away",
              status=row["forecast_status"], model_id=row["model_id"], timing="PRE_START",
              parent_row_sha256=digest(row), contracts=[], products={})
    for p, native in row["distributions"].items():
        rr["products"][p] = dict(native, product=p, league="cbb", settlement=law,
                                  model_id=row["model_id"], distribution_sha256=digest(native))
    for p, sides in (("margin", ("HOME", "AWAY")), ("total", ("OVER", "UNDER")),
                     ("moneyline", ("HOME", "AWAY"))):
        for side in sides:
            q = dict(kind="contract", product=p, side=side,
                     line=None if p == "moneyline" else (145 if p == "total" else (-1.5 if side == "HOME" else 1.5)),
                     settlement=law, home="Home", away="Away", event_start=row["start_time_utc"],
                     provider="TEST_ONLY", source_sha256="a" * 64, retrieved=card["as_of_utc"],
                     observed=None, clock_basis="RETRIEVAL_ONLY", american_odds=-110)
            pwin = .7 if side == sides[0] else .3
            rr["contracts"].append(dict(snapshot=q, probabilities=dict(win=pwin, push=0, loss=1-pwin)))
    review = dict(schema="sports.cross_league_forecast_review.v1", league="cbb", phase="pregame",
                  created_at_utc="2026-12-04T20:02:00Z", parent_card_sha256=digest(card),
                  action_authority=False, rows=[rr])
    return card, review


def rebind(card, review):
    review["parent_card_sha256"] = digest(card)
    for r, rr in zip(card["forecasts"], review["rows"]):
        rr["parent_row_sha256"] = digest(r)


def nba_fixture():
    card, review = fixture()
    row, rr = card["forecasts"][0], review["rows"][0]
    card["league"] = "NBA"
    row.update(event_id="NBA:1", model_id="TEST_ONLY.native.winner", model_p=.7, model_winner="Home")
    rr.update(event_id="NBA:1", model_id=row["model_id"], contracts=[])
    review["league"] = "nba"
    for product, law in rr["products"].items():
        law.update(schema="sports.discrete_distribution.research.v1", league="nba", settlement="FULL_GAME_OT",
                   model_id="TEST_ONLY.separate." + product, action_authority=False,
                   prospective_grade_eligible=False, provenance=dict(event_id="NBA:1", cutoff=card["as_of_utc"]))
        law.pop("distribution_sha256")
        law["distribution_sha256"] = digest(law)
    rebind(card, review)
    return card, review


class CompletenessTests(unittest.TestCase):
    def test_complete_products_and_contracts_without_mutating_sources(self):
        card, review = fixture()
        original = copy.deepcopy((card, review))
        result = assess_card("cbb", card, ["CBB:1"], review)
        self.assertEqual((card, review), original)
        s = result["summary"]
        self.assertTrue(s["full_forecast_products"])
        self.assertTrue(s["full_diagnostic_contracts"])
        self.assertEqual(s["product_counts"], dict(winner=1, margin=1, total=1))
        self.assertFalse(s["independent_full_slate_census_verified"])
        self.assertFalse(s["action_authority"])

    def test_no_quote_does_not_remove_forecast_credit(self):
        card, review = fixture()
        review["rows"][0]["contracts"] = []
        s = assess_card("cbb", card, ["CBB:1"], review)["summary"]
        self.assertTrue(s["full_forecast_products"])
        self.assertFalse(s["full_diagnostic_contracts"])
        self.assertEqual(s["diagnostic_contract_events"], dict(moneyline=0, margin=0, total=0))

    def test_no_review_retains_native_winner_only(self):
        card, _ = fixture()
        s = assess_card("cbb", card, ["CBB:1"])["summary"]
        self.assertEqual(s["verified_winner_count"], 1)
        self.assertEqual(s["all_three_count"], 0)
        self.assertEqual(s["missing_required_products"][0]["products"], ["margin", "total"])

    def test_missing_total_is_incomplete_despite_verified_winner(self):
        card, review = fixture()
        del review["rows"][0]["products"]["total"]
        s = assess_card("cbb", card, ["CBB:1"], review)["summary"]
        self.assertEqual(s["product_counts"], dict(winner=1, margin=1, total=0))
        self.assertFalse(s["full_forecast_products"])

    def test_only_exact_native_d1_exclusion_leaves_denominator(self):
        for league, reason, count in (("cbb", "OUTSIDE_VERIFIED_D1_PAIR", 0),
                                     ("cbb", "OUTSIDE_VERIFIED_D1_PAIR:extra", 1),
                                     ("cbb", "RECONCILIATION_HOLD:TIP_RECONCILIATION_REQUIRED", 1),
                                     ("nba", "OUTSIDE_VERIFIED_D1_PAIR", 1)):
            with self.subTest(league=league, reason=reason):
                card, _ = fixture()
                row = card["forecasts"][0]
                card["league"] = league.upper()
                row.update(event_id=league.upper()+":1", forecast_status="UNAVAILABLE", reason=reason)
                s = assess_card(league, card, [])["summary"]
                self.assertEqual(s["required_count"], count)

    def test_duplicate_missing_extra_and_scheduled_count_fail(self):
        for case in ("duplicate", "missing_verified", "extra_verified", "scheduled"):
            card, review = fixture()
            verified = ["CBB:1"]
            if case == "duplicate":
                card["forecasts"].append(copy.deepcopy(card["forecasts"][0]))
                card["scheduled"] = 2
            elif case == "missing_verified":
                verified = []
            elif case == "extra_verified":
                verified += ["CBB:2"]
            else:
                card["scheduled"] = 0
            rebind(card, review)
            with self.subTest(case=case):
                s = assess_card("cbb", card, verified, review)["summary"]
                self.assertFalse(s["full_forecast_products"])
                self.assertTrue(s["errors"])

    def test_missing_native_rows_retain_siblings_and_count_unknown_slots(self):
        card, review = fixture()
        card["scheduled"] = 3
        rebind(card, review)
        result = assess_card("cbb", card, ["CBB:1"], review)
        s = result["summary"]
        self.assertEqual(s["errors"], [])
        self.assertEqual(s["raw_count"], 1)
        self.assertEqual(s["declared_scheduled_count"], 3)
        self.assertEqual(s["unrepresented_event_count"], 2)
        self.assertEqual(s["unrepresented_required_products"], dict(winner=2, margin=2, total=2))
        self.assertEqual(s["required_count"], 3)
        self.assertEqual(s["product_counts"], dict(winner=1, margin=1, total=1))
        self.assertFalse(s["full_forecast_products"])
        self.assertFalse(s["full_diagnostic_contracts"])
        self.assertEqual([r["event_id"] for r in result["rows"]], ["CBB:1"])
        card["scheduled_game_count"] = 4
        rebind(card, review)
        self.assertIn("SCHEDULED_COUNT_CONFLICT", assess_card("cbb", card, ["CBB:1"], review)["summary"]["errors"])

    def test_wrong_parent_row_and_late_review_do_not_credit_distributions(self):
        for change in ("parent", "row", "late", "phase", "timing"):
            card, review = fixture()
            if change == "parent": review["parent_card_sha256"] = "0" * 64
            if change == "row": review["rows"][0]["parent_row_sha256"] = "0" * 64
            if change == "late": review["created_at_utc"] = card["forecasts"][0]["start_time_utc"]
            if change == "phase": review["phase"] = "live"
            if change == "timing": review["rows"][0]["timing"] = "POST_START"
            with self.subTest(change=change):
                s = assess_card("cbb", card, ["CBB:1"], review)["summary"]
                self.assertEqual(s["product_counts"], dict(winner=1, margin=0, total=0))

    def test_late_native_cutoff_and_invalid_probabilities(self):
        for change in ("late", "earliest_cutoff", "boolean", "nan", "range"):
            card, review = fixture()
            row = card["forecasts"][0]
            if change == "late": card["generated_at_utc"] = row["start_time_utc"]
            if change == "earliest_cutoff": row["pregame_cutoff_utc"] = card["generated_at_utc"]
            if change == "boolean": row["p_home_win"] = True
            if change == "nan": row["p_home_win"] = float("nan")
            if change == "range": row["p_home_win"] = 1.1
            # No trusted review can be bound to NaN JSON; native coverage must still fail.
            with self.subTest(change=change):
                s = assess_card("cbb", card, ["CBB:1"])["summary"]
                self.assertEqual(s["verified_winner_count"], 0)
                self.assertFalse(s["full_forecast_products"])

    def test_invalid_distribution_identity_support_mass(self):
        changes = [dict(product="margin"), dict(league="nba"), dict(model_id="OTHER"),
                   dict(settlement="UNKNOWN"), dict(support=[140, 140]), dict(support=[140.0, 150]),
                   dict(masses=[True, 0]), dict(masses=[float("inf"), 0]), dict(masses=[.2, .2]),
                   dict(masses=[-.1, 1.1])]
        for changeset in changes:
            card, review = fixture()
            review["rows"][0]["products"]["total"].update(changeset)
            with self.subTest(changeset=changeset):
                s = assess_card("cbb", card, ["CBB:1"], review)["summary"]
                self.assertEqual(s["product_counts"], dict(winner=1, margin=1, total=0))

    def test_two_sides_same_line_source_clock_and_probability_required(self):
        for change in ("one_side", "different_line", "different_source", "late", "mass", "opposing", "boolean_price"):
            card, review = fixture()
            contracts = review["rows"][0]["contracts"]
            q = contracts[1]["snapshot"]
            if change == "one_side": del contracts[1]
            if change == "different_line": q["line"] = 2.5
            if change == "different_source": q["source_sha256"] = "b"*64
            if change == "late": q["retrieved"] = "2026-12-04T20:01:00Z"
            if change == "mass": contracts[1]["probabilities"]["win"] = .9
            if change == "opposing": contracts[1]["probabilities"] = dict(win=.5, push=0, loss=.5)
            if change == "boolean_price": q["american_odds"] = True
            with self.subTest(change=change):
                s = assess_card("cbb", card, ["CBB:1"], review)["summary"]
                self.assertTrue(s["full_forecast_products"])
                self.assertEqual(s["diagnostic_contract_events"]["margin"], 0)

    def test_independent_distribution_identity_is_preserved_and_hash_checked(self):
        card, review = nba_fixture()
        row, rr = card["forecasts"][0], review["rows"][0]
        result = assess_card("nba", card, ["NBA:1"], review)
        self.assertTrue(result["summary"]["full_forecast_products"])
        self.assertEqual(result["rows"][0]["products"]["margin"]["model_id"], "TEST_ONLY.separate.margin")
        original = copy.deepcopy(rr["products"]["margin"])
        for change in ("unknown_schema", "missing_schema", "missing_hash", "authority", "grade_eligibility"):
            law = copy.deepcopy(original)
            if change == "unknown_schema": law["schema"] = "unregistered_fake_law"
            if change == "missing_schema": law.pop("schema")
            if change == "missing_hash": law.pop("distribution_sha256")
            if change == "authority": law["action_authority"] = True
            if change == "grade_eligibility": law["prospective_grade_eligible"] = True
            # Valid hash cannot legitimize an unrecognized schema or authority.
            if change != "missing_hash":
                law.pop("distribution_sha256", None)
                law["distribution_sha256"] = digest(law)
            rr["products"]["margin"] = law
            with self.subTest(change=change):
                result = assess_card("nba", card, ["NBA:1"], review)
                self.assertFalse(result["summary"]["full_forecast_products"])
                self.assertEqual(result["summary"]["verified_winner_count"], 1)
        rr["products"]["margin"] = original
        rr["products"]["margin"]["masses"] = [.4, .6]
        result = assess_card("nba", card, ["NBA:1"], review)
        self.assertFalse(result["summary"]["full_forecast_products"])
        self.assertEqual(result["summary"]["verified_winner_count"], 1)

    def test_impossible_zero_support_rejected_with_recomputed_hash(self):
        for product in ("margin", "total"):
            card, review = nba_fixture()
            law = review["rows"][0]["products"][product]
            law["support"] = [0, 3]
            law.pop("distribution_sha256")
            law["distribution_sha256"] = digest(law)
            result = assess_card("nba", card, ["NBA:1"], review)
            self.assertFalse(result["summary"]["full_forecast_products"])
            self.assertEqual(result["rows"][0]["products"][product]["reasons"],
                             ["DISTRIBUTION_ILLEGAL_FINAL_TIE_OR_ZERO_TOTAL"])

    def test_mls_draw_and_all_three_quoted_outcomes(self):
        card, review = nba_fixture()
        row, rr = card["forecasts"][0], review["rows"][0]
        card["league"] = "MLS"
        row.update(event_id="MLS:1", model_p=.5, model_winner="Draw",
                   diagnostics=dict(outcome_order=["away", "draw", "home"], analytic_probabilities=[.2, .5, .3]))
        review["league"] = "mls"
        rr["event_id"] = "MLS:1"
        for product, law in rr["products"].items():
            law.update(league="mls", settlement="REGULATION_90_STOPPAGE")
            law["provenance"]["event_id"] = "MLS:1"
            law["support"] = [0, 3]
            law.pop("distribution_sha256")
            law["distribution_sha256"] = digest(law)
        for side, probability in (("AWAY", .2), ("DRAW", .5), ("HOME", .3)):
            snapshot = dict(kind="contract", product="moneyline", side=side, line=None, settlement="REGULATION_90_STOPPAGE",
                            home="Home", away="Away", event_start=row["start_time_utc"], provider="TEST_ONLY",
                            source_sha256="b"*64, retrieved=card["as_of_utc"], observed=None, clock_basis="RETRIEVAL_ONLY", american_odds=110)
            rr["contracts"].append(dict(snapshot=snapshot, probabilities=dict(win=probability, push=0, loss=1-probability)))
        rebind(card, review)
        result = assess_card("mls", card, ["MLS:1"], review)
        self.assertTrue(result["summary"]["full_forecast_products"])
        self.assertEqual(result["summary"]["diagnostic_contract_events"]["moneyline"], 1)
        rr["contracts"] = [c for c in rr["contracts"] if c["snapshot"]["side"] != "DRAW"]
        result = assess_card("mls", card, ["MLS:1"], review)
        self.assertEqual(result["summary"]["diagnostic_contract_events"]["moneyline"], 0)
        row["model_p"] = .9
        rebind(card, review)
        result = assess_card("mls", card, ["MLS:1"], review)
        self.assertEqual(result["summary"]["verified_winner_count"], 0)


class FinalizeCompletenessTests(unittest.TestCase):
    def run_finalize(self, *, missing_total=False, missing_quotes=False, unrepresented=0):
        from scripts import daily_card_workflow as d
        card, review = fixture()
        card["scheduled"] += unrepresented
        rebind(card, review)
        if missing_total:
            del review["rows"][0]["products"]["total"]
        if missing_quotes:
            review["rows"][0]["contracts"] = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs, output = root / "inputs", root / "output"
            for label in ("raw-operational", "raw-recovery", *d.LEAGUES):
                stage = inputs / f"evidence-{label}-2026-12-04-123-1"
                stage.mkdir(parents=True)
                receipt = dict(stage=label, date="2026-12-04", run_id="123", run_attempt="1", action_authority=False,
                               status="ACQUIRED" if label.startswith("raw-") else d.EMPTY_PROVIDER)
                if label == "cbb":
                    d.write(stage / "native/card.json", card)
                    d.write(stage / "forecast_review.json", review)
                    receipt.update(status="VERIFIED_NATIVE_OUTPUT", card="native/card.json",
                                   card_sha256=d.digest(stage / "native/card.json"), verified_event_ids=["CBB:1"])
                d.write(stage / "stage_receipt.json", receipt)
                d.write(stage / "stage_manifest.json", d.manifest(stage, "stage_manifest.json"))
            env = dict(GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1", DOWNLOAD_OUTCOME="success", JOB_RESULTS="{}")
            with patch.dict(os.environ, env):
                rc = d.finalize("2026-12-04", inputs, output)
            d.verify_manifest(output)
            report, coverage, board = (d.read(output / f) for f in ("report.json", "completeness.json", "board.json"))
            self.assertEqual(report["completeness_sha256"], d.digest(output / "completeness.json"))
            self.assertEqual(report["failed_stages"], [])
            self.assertEqual(len(board), 1)
            self.assertTrue(board[0]["verified_pregame"])
            self.assertEqual(board[0]["winner_probability"], .7)
            return rc, report, coverage

    def test_green_stages_with_missing_total_fail_completion_and_retain_winner(self):
        rc, report, coverage = self.run_finalize(missing_total=True)
        self.assertEqual(rc, 2)
        self.assertEqual(report["incomplete_product_leagues"], ["cbb"])
        self.assertEqual(report["delivery_status"], "DELIVERY_INCOMPLETE")
        self.assertEqual(coverage["leagues"]["cbb"]["summary"]["verified_winner_count"], 1)

    def test_missing_quotes_alone_leave_forecast_products_complete(self):
        rc, report, coverage = self.run_finalize(missing_quotes=True)
        self.assertEqual(rc, 0)
        self.assertEqual(report["incomplete_product_leagues"], [])
        self.assertTrue(coverage["leagues"]["cbb"]["summary"]["full_forecast_products"])
        self.assertFalse(coverage["leagues"]["cbb"]["summary"]["full_diagnostic_contracts"])

    def test_unrepresented_native_slots_fail_full_delivery_but_keep_valid_row(self):
        rc, report, coverage = self.run_finalize(unrepresented=2)
        self.assertEqual(rc, 2)
        self.assertEqual(report["failed_stages"], [])
        self.assertEqual(report["incomplete_product_leagues"], ["cbb"])
        s = coverage["leagues"]["cbb"]["summary"]
        self.assertEqual(s["required_count"], 3)
        self.assertEqual(s["unrepresented_event_count"], 2)
        self.assertEqual(s["verified_winner_count"], 1)
        self.assertEqual(s["errors"], [])

    def test_invalid_native_stage_cannot_credit_board_and_valid_sibling_survives(self):
        from scripts import daily_card_workflow as d
        for defect in ("invalid_probability", "late", "duplicate"):
            card, review = nba_fixture()
            if defect == "invalid_probability": card["forecasts"][0]["model_p"] = 1.1
            if defect == "late": card["generated_at_utc"] = card["forecasts"][0]["start_time_utc"]
            if defect == "duplicate":
                card["forecasts"].append(copy.deepcopy(card["forecasts"][0]))
                card["scheduled"] = 2
            rebind(card, review)
            good_card, good_review = fixture()
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                inputs, output = root / "inputs", root / "output"
                for label in ("raw-operational", "raw-recovery", *d.LEAGUES):
                    stage = inputs / f"evidence-{label}-2026-12-04-123-1"
                    stage.mkdir(parents=True)
                    receipt = dict(stage=label, date="2026-12-04", run_id="123", run_attempt="1", action_authority=False,
                                   status="ACQUIRED" if label.startswith("raw-") else d.EMPTY_PROVIDER)
                    if label in {"nba", "cbb"}:
                        native, supplement = (card, review) if label == "nba" else (good_card, good_review)
                        d.write(stage / "native/card.json", native)
                        d.write(stage / ("native/forecast_review.json" if label == "nba" else "forecast_review.json"), supplement)
                        receipt.update(status="VERIFIED_NATIVE_OUTPUT", card="native/card.json",
                                       card_sha256=d.digest(stage / "native/card.json"), verified_event_ids=[label.upper()+":1"])
                    d.write(stage / "stage_receipt.json", receipt)
                    d.write(stage / "stage_manifest.json", d.manifest(stage, "stage_manifest.json"))
                with patch.dict(os.environ, dict(GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1", DOWNLOAD_OUTCOME="success", JOB_RESULTS="{}")):
                    self.assertEqual(d.finalize("2026-12-04", inputs, output), 2)
                report, board = d.read(output / "report.json"), d.read(output / "board.json")
                self.assertEqual(report["stage_results"]["nba"]["status"], "MISSING_OR_INVALID_ARTIFACT")
                self.assertEqual(report["stage_results"]["cbb"]["status"], "VERIFIED_NATIVE_OUTPUT")
                self.assertEqual([r["event_id"] for r in board], ["CBB:1"])
                self.assertTrue(board[0]["verified_pregame"])
                d.verify_manifest(output)


if __name__ == "__main__":
    unittest.main()
