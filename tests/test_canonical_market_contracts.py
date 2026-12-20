"""A synthetic source packet and frozen discrete laws exercise persistence without running inference."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pipelines.cards.forecast_review import cbb_products
from scripts import canonical_market_contracts as contracts

d = contracts.daily
D = contracts.D
DAY = "2020-12-07T"
CAPTURE, ISSUE, REVIEW, ARTIFACT, REGISTER, START, FINAL = [
    DAY + v + ":00Z" for v in ("10:00", "10:01", "10:02", "10:03", "10:04", "12:00", "15:00")]


class MarketContracts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.stage, self.root = self.base / "stage", self.base / "registry"
        self.card_file = self.stage / "native/card.json"
        self.eid = "CBB:100"
        self.context = {"repository": "test/fixture", "run_id": "15", "run_attempt": "1", "source_sha": "c" * 40}
        self.artifact = {"id": 123, "digest": "sha256:" + "b" * 64, "created_at": ARTIFACT}
        self.row = {"forecast_status": "FORECAST_GENERATED", "event_id": self.eid, "home_team": "Home",
                    "away_team": "Away", "start_time_utc": START, "p_home_win": 0.51, "model_id": "test-cbb",
                    "settlement": "FULL_GAME_INCLUDING_OVERTIME", "model_input_snapshot": {"h": "1", "a": "2"},
                    "input_snapshot_hash": "a" * 64, "model_state_config_hash": "e" * 64,
                    "distributions": {"margin": {"support": [0, 2, 3], "masses": [.75, .1, .15]},
                                      "total": {"support": [148, 150, 152], "masses": [.8, .1, .1]}}}
        self.card = {"league": "CBB", "forecasts": [self.row], "as_of_utc": CAPTURE, "generated_at_utc": ISSUE}
        d.write(self.card_file, self.card)
        card_sha = d.digest(self.card_file)
        d.write(self.root / "cards" / (card_sha + ".json"), self.card)
        def side(line):
            return {"close": {"line": line, "odds": "-110"}}
        self.event = {"id": "100", "date": START, "status": {"type": {"state": "pre"}}, "competitions": [{
            "competitors": [{"id": str(i), "homeAway": s, "team": {"displayName": s.title()}}
                            for i, s in enumerate(("home", "away"), 1)],
            "odds": [{"provider": {"name": "Test Book"}, "pointSpread": {"home": side("-2"), "away": side("+2")},
                      "total": {"over": side("o151"), "under": side("u151")}}]}]}
        src_path = self.stage / "inputs/board.json"
        d.write(src_path, {"events": [self.event]})
        body_sha = d.digest(src_path)
        url = d.SCHEDULE_BASE + "basketball/mens-college-basketball/scoreboard?dates=20201207"
        d.write(self.stage / "inputs/manifest.json", {"entries": [{"kind": "scoreboard", "url": url, "file": "board.json",
                "retrieved_at_utc": CAPTURE, "sha256": body_sha}]})
        source = {"100": {"event": self.event, "retrieved_at_utc": CAPTURE, "source_sha256": body_sha}}
        packet = contracts.scoreboard_context("cbb", source, [{**self.row, "home_id": "1", "away_id": "2"}])
        self.packet = self.stage / "forecast_review_inputs.json"
        d.write(self.packet, packet)
        laws = cbb_products(self.row)
        self.item = {"event_id": self.eid, "start": START, "home": "Home", "away": "Away", "timing": "PRE_START",
                     "parent_row_sha256": D.digest(self.row), "products": laws,
                     "contracts": [{"snapshot": q, "probabilities": contracts.score_contract(laws[q["product"]], q)}
                                   for q in packet["events"][self.eid]]}
        doc = {"schema": "sports.cross_league_forecast_review.v1", "phase": "pregame", "league": "cbb",
               "created_at_utc": REVIEW, "parent_input_cutoff_utc": CAPTURE, "parent_writer_utc": ISSUE,
               "context_packet_sha256": [d.digest(self.packet)], "action_authority": False,
               "parent_card_sha256": D.digest(self.card), "rows": [self.item]}
        d.write(self.stage / "forecast_review.json", doc)
        self.parent = {k: self.row[k] for k in ("event_id", "model_id", "home_team", "away_team", "start_time_utc",
                                                "input_snapshot_hash", "model_state_config_hash")}
        self.parent.update(receipt_id="native", product="home_win_binary", league="CBB", card_sha256=card_sha,
                           artifact=self.artifact, run_id=15)
        d.write(self.root / "registry.json", {"schema": contracts.canonical_forecasts.SCHEMA, "forecasts": {"native": self.parent}})

    def enroll(self, clock):
        with patch.object(contracts, "utcnow", return_value=clock):
            return contracts.enroll(self.card_file, self.stage, self.artifact, self.context, self.root)

    def final(self):
        event = copy.deepcopy(self.event)
        event["status"] = {"period": 2, "type": {"state": "post", "name": "STATUS_FINAL", "completed": True}}
        for side, score in zip(event["competitions"][0]["competitors"], (76, 74), strict=True):
            side["score"] = str(score)
        path = self.base / "final.json"
        body = {"events": [event]}
        d.write(path, body)
        source = {"source_url": contracts.canonical_results.source_urls(self.parent)[0], "raw_path": str(path),
                  "source_sha256": d.digest(path), "fetched_at_utc": FINAL}
        return contracts.canonical_results.parse_espn(body, self.parent, source)

    def test_candidate_writer_binds_first_receipt_and_never_backfills(self):
        path = self.root / "market_products/receipts/test.json"
        record = dict(league="CBB", model_id=contracts.canonical_cbb.MODEL, artifact_created_utc=ARTIFACT,
                      certified_calibration_eligible=False, action_authority=False, official_units=0)
        # Isolate writer mechanics from candidate eligibility, covered in the research suite.
        frozen = dict(record, research_selection={"decision_at_utc": REGISTER})
        with patch.object(contracts.candidate, "freeze", return_value=frozen) as freeze, \
                patch.object(contracts.candidate, "persist") as persist:
            with patch.object(contracts, "utcnow", return_value=REGISTER):
                self.assertEqual(contracts.save_receipt(path, record, START), "added")
            freeze.assert_called_once_with(record, REGISTER, "v1")
            self.assertEqual(d.read(path)["contract"], frozen)
            with patch.object(contracts, "utcnow", return_value=FINAL):
                self.assertEqual(contracts.save_receipt(path, record, START), "existing")
                legacy = path.with_name("legacy.json")
                d.write(legacy, dict(contract=record, registered_at_utc=REGISTER))
                self.assertEqual(contracts.save_receipt(legacy, record, START), "existing")
                self.assertEqual(d.read(legacy)["contract"], record)
            persist.assert_called_once_with(self.root, frozen, d.digest(path))
            self.assertEqual(freeze.call_count, 2)
            freeze.assert_called_with(record, REGISTER, "v1")
            self.assertEqual(contracts.freeze_candidate(self.row | {"league": "CBB"}, REGISTER),
                             self.row | {"league": "CBB"})
            self.assertEqual(freeze.call_count, 2)

    def test_registrations_settle_independently_and_retry_after_tip_is_byte_identical(self):
        before = (self.root / "registry.json").read_bytes()
        first = self.enroll(REGISTER)
        self.assertEqual(first["held"], [])
        self.assertEqual(sorted(first["coverage"][self.eid]), ["margin", "total"])
        retry = self.enroll(FINAL)
        self.assertEqual(retry["existing"], first["added"])
        self.assertEqual(retry["added"], [])
        self.assertEqual(retry["readback_files"], first["readback_files"])
        self.assertEqual(before, (self.root / "registry.json").read_bytes())
        final = self.final()
        outcome = contracts.grade(self.root, [final])
        self.assertEqual(set(outcome["added"]), set(first["added"]))
        ledger = self.root / "market_products/grades.jsonl"
        original = ledger.read_bytes()
        grades = {g["quote"]["side"]: g for g in contracts.canonical_forecasts.load_ledger(ledger)}
        self.assertEqual(grades["AWAY"]["outcome"], "PUSH")
        self.assertIsNone(grades["AWAY"]["brier_decisive"])
        self.assertEqual(grades["UNDER"]["outcome"], "WIN")
        self.assertEqual(contracts.grade(self.root, [final])["added"], [])
        self.assertEqual(ledger.read_bytes(), original)

    def test_late_attempt_and_missing_parent_cannot_create_receipts(self):
        self.assertEqual({x["reason"] for x in self.enroll(START)["held"]}, {"REGISTRATION_NOT_PREGAME"})
        self.artifact["id"] = 17
        result = self.enroll(REGISTER)
        self.assertEqual(result["held"][0]["reason"], "NO_MATCHING_REGISTERED_PARENT")
        self.assertFalse((self.root / "market_products/receipts").exists())

    def test_unpriced_selected_side_is_held_and_positive_line_stays_oriented(self):
        item = copy.deepcopy(self.item)
        item["contracts"] = [c for c in item["contracts"] if c["snapshot"]["side"] != "AWAY"]
        selected, held = contracts.selected_quotes("cbb", self.row, item, CAPTURE)
        self.assertEqual([q["side"] for q in selected], ["UNDER"])
        self.assertEqual(held[0]["reason"], "SELECTED_SIDE_WITHOUT_PRICE")
        home = next(c["snapshot"] for c in self.item["contracts"] if c["snapshot"]["side"] == "HOME")
        over = next(c["snapshot"] for c in self.item["contracts"] if c["snapshot"]["side"] == "OVER")
        final = self.final()
        with self.assertRaisesRegex(ValueError, "CONTRACT_FINAL_IDENTITY_OR_TERMS"):
            contracts.settle({**self.parent, "quote": over}, {**final, "home_score": final["away_score"]})
        for quote, expected in [(home, "PUSH"), (over, "LOSS")]:
            self.assertEqual(contracts.settle({**self.parent, "quote": quote, "probabilities": {"win": .4, "loss": .5}}, final)["outcome"], expected)

    def test_pro_availability_requires_bound_spread_and_never_invents_a_total(self):
        for league in ("nba", "nhl"):
            with self.subTest(league=league):
                stage, root = self.base / league, self.base / (league + "-registry")
                eid = league.upper() + ":100"
                event = {"event_id": eid, "start_time_utc": START, "home_team": "Home", "away_team": "Away",
                         "home_id": "1", "away_id": "2"}
                model = contracts.availability.IDS[league]
                row = {**event, "model_id": model, "forecast_status": "FORECAST_GENERATED",
                       "availability_execution": {"packet": {"event": event}}, "input_snapshot_hash": "d" * 64,
                       "model_state_config_hash": "e" * 64}
                card = {**self.card, "league": league.upper(), "forecasts": [row]}
                card_file = stage / "card/diagnostic_card.json"
                d.write(card_file, card)
                raw_path = stage / "quote-sources/scoreboard.json"
                d.write(raw_path, {"events": [self.event]})
                sha = d.digest(raw_path)
                source = {"100": {"event": self.event, "retrieved_at_utc": CAPTURE, "source_sha256": sha}}
                d.write(raw_path.parent / "sources.json", [{"sha256": sha, "file": raw_path.name, "retrieved_at_utc": CAPTURE,
                        "url": d.SCHEDULE_BASE + contracts.canonical_results.ROUTES[league.upper()] + "/scoreboard?dates=20201207"}])
                packet = contracts.scoreboard_context(league, source, [event])
                packet_path = stage / "forecast_review_inputs.json"
                d.write(packet_path, packet)
                law = D.make_distribution([-1, 2, 3], [.75, .1, .15], league=league, product="margin",
                                          settlement=contracts.BINARY_SETTLEMENT[league], model_id=model, provenance={})
                quotes = [q for q in packet["events"][eid] if q["product"] == "margin"]
                item = {**self.item, "event_id": eid, "products": {"margin": law}, "parent_row_sha256": D.digest(row),
                        "contracts": [{"snapshot": q, "probabilities": contracts.score_contract(law, q)} for q in quotes]}
                review = {**d.read(self.stage / "forecast_review.json"), "league": league, "rows": [item],
                          "parent_card_sha256": D.digest(card), "context_packet_sha256": [d.digest(packet_path)]}
                d.write(card_file.parent / "forecast_review.json", review)
                parent = {**self.parent, "event_id": eid, "model_id": model, "league": league.upper(),
                          "card_sha256": d.digest(card_file), "input_snapshot_hash": row["input_snapshot_hash"]}
                stored = {"schema": contracts.canonical_forecasts.SCHEMA, "forecasts": {"native": parent}}
                d.write(root / "registry.json", stored)
                with patch.object(contracts, "utcnow", return_value=REGISTER):
                    held = contracts.enroll(card_file, stage, self.artifact, self.context, root)
                    self.assertEqual(held["held"][0]["reason"], "AVAILABILITY_CONSUMPTION_UNBOUND")
                    evidence = {"margin_law": law, "quoted_contracts": quotes, "published_products": [
                        {"quote_sha256": D.digest(q), "product": "margin", "probabilities": contracts.score_contract(law, q),
                         "feature_vector_sha256": row["input_snapshot_hash"]} for q in quotes]}
                    parent["availability_product_evidence"] = contracts.availability.put(root, evidence)
                    (root / "registry.json").write_text(json.dumps(stored))
                    result = contracts.enroll(card_file, stage, self.artifact, self.context, root)
                self.assertEqual(result["coverage"], {eid: ["margin"]})
                self.assertEqual(result["held"], [{"event_id": eid, "product": "total", "reason": "NO_ENROLLED_PRODUCT_LAW"}])

    def test_source_tamper_and_changed_saved_probability_block(self):
        self.enroll(REGISTER)
        path = next((self.root / "market_products/receipts").glob("*.json"))
        payload = d.read(path)
        payload["contract"]["probabilities"]["win"] = .001
        path.write_text(json.dumps(payload))
        result = self.enroll(REGISTER)
        self.assertTrue(any("FIRST_CONTRACT_CONFLICT" in h["reason"] for h in result["held"]))
        with self.assertRaisesRegex(ValueError, "REGISTERED_CONTRACT_REPLAY"):
            contracts.grade(self.root, [self.final()])
        board = self.stage / "inputs/board.json"
        board.write_bytes(b'{}')
        self.assertTrue(any("UNVERIFIED_SCOREBOARD_SOURCE" in h["reason"] for h in self.enroll(REGISTER)["held"]))


if __name__ == "__main__":
    unittest.main()
