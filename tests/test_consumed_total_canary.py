"""Research-only round trip through the NFL producer and selected total receipt."""
import copy
import csv
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from models.nfl.contextual.features import AVAIL_FEATURES
from models.nfl.contextual.model import load_artifact
from pipelines.cards import forecast_review
from pipelines.cards.adapters import nfl
from scripts import card_admission as gate, nfl_official_status as official
from scripts.card_market_directions import market_cells
from scripts.card_summary_evidence import event_reviews
from scripts.generate_card_force import normalize

CUTOFF = "2026-09-14T10:00:00Z"
# Controlled test clock. This is never used as a historical issuance receipt.
FIXTURE_ISSUE = "2026-09-14T10:01:00Z"
EDITION = "2026-09-14T09:30:00Z"
URL = "https://www.nfl.com/news/nfl-week-1-injury-report-2026-season"
SOURCES = Path(__file__).parent / "fixtures/dec06_nfl_total_sources.zip"


def csv_rows(archive, name):
    return list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig"))))


class ConsumptionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_edition(self, designation, *, edition=EDITION, omit_home=False, include_weather=False, semantic_child=False):
        package = json.loads((nfl.DATA / "event_package_v2.json").read_bytes())
        event = next(e for e in package["events"] if e["event_id"] == "2026_01_DEN_KC")
        packet = package["event_inputs"][event["event_id"]]
        # Keep the real archived non-personnel features and opponents fixed across arms.
        # Isolate two synthetic editions instead of claiming the injected player was an actual absence.
        if not include_weather:
            packet["context"].pop("weather", None)
        personnel = packet["context"]["personnel"]["state"]
        personnel["injury_observations"] = []
        personnel["reserve_absences"] = []
        raw = (f'<link rel="canonical" href="{URL}"><time dateTime="{edition}"></time>'
               f"<h3>BRONCOS</h3><ul><li>{designation}: RB Fixture Runner (knee)</li></ul>")
        if not omit_home:
            raw += "<h3>CHIEFS</h3><ul><li>QUESTIONABLE: WR Fixture Receiver (foot)</li></ul>"
        raw = raw.encode()
        source = official.retain(self.root, raw)
        receipt = {"url": URL, "sha256": source["sha256"], "status": 200,
                   "start_utc": "2026-09-14T09:44:59Z", "fetched_utc": "2026-09-14T09:45:00Z"}
        packet["official_game_status"] = {"source": source, "receipt": official.retain(self.root, json.dumps(receipt).encode())}
        state = {"model": load_artifact(nfl.DATA / "model_packed.json"),
                 "recovered": json.loads((nfl.DATA / "recovered_parameters.json").read_bytes()),
                 "package": package, "cutoff": CUTOFF}
        with patch.dict(os.environ, {"NFL_CONTEXT_PACKAGE": str(self.root / "package.json"),
                                      "SPORTS_RESEARCH_DRAW_OUTPUT": str(self.root / "draws")}):
            from pipelines.cards.semantic_identity import LEGACY, SEMANTIC
            original = json.dumps(packet, sort_keys=True)
            result = official.forecast_with_designations(nfl, event, state, semantics=SEMANTIC if semantic_child else LEGACY,
                                                        model_id=gate.COMBINED)
            self.assertEqual(original, json.dumps(packet, sort_keys=True))
            row = normalize(event, result)
        card = {"league": "NFL", "as_of_utc": CUTOFF, "generated_at_utc": FIXTURE_ISSUE, "forecasts": [row]}
        quotes = [dict(kind="contract", product="total", line=41.5, side=side, settlement="FULL_GAME_OT_REGULAR",
                       provider="Synthetic canary", source_sha256=hashlib.sha256(b"canary market").hexdigest(),
                       american_odds=-110, event_start=event["start_time_utc"], home=event["home_team"],
                       away=event["away_team"], observed="2026-09-14T09:50:00Z", retrieved="2026-09-14T09:51:00Z")
                  for side in ("OVER", "UNDER")]
        review = forecast_review.build(card, source_root=self.root, context={
            "phase": "pregame", "league": "nfl", "events": {event["event_id"]: quotes}})
        item = event_reviews(card, review)[event["event_id"]]
        gate.input_gate("nfl", row, item, self.root, True, cutoff=CUTOFF)
        self.assertEqual([c["snapshot"]["side"] for c in item["contracts"]], ["OVER", "UNDER"])
        self.assertIn("41.5", market_cells("nfl", row, item, True, CUTOFF)[2])
        return row, item

    def test_player_out_changes_consumed_vector_and_rendered_contract(self):
        before, old = self.run_edition("QUESTIONABLE")
        after, new = self.run_edition("OUT")
        same, unchanged = self.run_edition("QUESTIONABLE", edition="2026-09-14T09:31:00Z")
        inputs = before["model_input_snapshot"]
        changed = {key for key in inputs if inputs[key] != after["model_input_snapshot"][key]}
        # The affected back is on the away team. Counts and home-minus-away
        # orientation have known signs. The fitted game total has no prescribed sign.
        deltas = {k: after["model_input_snapshot"][k] - inputs[k] for k in changed}
        self.assertEqual(deltas, {"RB_out_sum": 1, "RB_questionable_sum": -1, "RB_out_diff": -1,
                                  "RB_questionable_diff": 1, "out_role_unknown_count": 1})
        self.assertTrue(changed <= set(AVAIL_FEATURES))
        self.assertEqual(inputs, same["model_input_snapshot"])
        old_law, new_law = old["products"]["total"], new["products"]["total"]
        self.assertEqual(old_law["masses"], unchanged["products"]["total"]["masses"])
        self.assertEqual(old_law["support"], unchanged["products"]["total"]["support"])
        self.assertEqual(old["contracts"][0]["probabilities"], unchanged["contracts"][0]["probabilities"])
        self.assertNotEqual(old_law["provenance"]["feature_vector_sha256"], new_law["provenance"]["feature_vector_sha256"])
        self.assertNotEqual(before["projected_total"], after["projected_total"])
        self.assertNotEqual(old["contracts"][0]["probabilities"]["win"], new["contracts"][0]["probabilities"]["win"])

        summaries = {}
        for name, row, review in (("questionable", before, old), ("out", after, new), ("same_designation_new_edition", same, unchanged)):
            law = review["products"]["total"]
            self.assertEqual({o["team"] for o in law["provenance"]["observations"]}, {"DEN", "KC"})
            actual_receipt = review["contracts"][0]["total_receipt"]
            self.assertEqual(actual_receipt["distribution_sha256"], law["distribution_sha256"])
            summaries[name] = dict(receipt=actual_receipt, lineage=law["provenance"], mean=row["projected_total"],
                                   p_over=review["contracts"][0]["probabilities"]["win"], total_location_check=review["total_location_check"])
        forged_identity = copy.deepcopy(after)
        forged_identity["availability_execution"]["native_run_id"] = forged_identity["diagnostics"]["identity"] = "a" * 64
        with self.assertRaisesRegex(gate.AdmissionError, "NFL_NATIVE_RUN_ID"):
            gate.input_gate("nfl", forged_identity, new, self.root, True, cutoff=CUTOFF)
        with self.assertRaisesRegex(gate.AdmissionError, "NFL_TOTAL_PARENT_CUTOFF"):
            gate.input_gate("nfl", after, new, self.root, True, cutoff="2026-09-14T16:00:00Z")
        tampered = copy.deepcopy(new)
        tampered["total_location_check"]["law_minus_qb_points"] += 1
        with self.assertRaisesRegex(gate.AdmissionError, "NFL_TOTAL_LOCATION_REVIEW"):
            gate.input_gate("nfl", after, tampered, self.root, True, cutoff=CUTOFF)
        wrong = copy.deepcopy(after)
        wrong["availability_execution"] = before["availability_execution"]
        with self.assertRaisesRegex(gate.AdmissionError, "NFL_AVAILABILITY_NOT_CONSUMED"):
            gate.input_gate("nfl", wrong, new, self.root, True, cutoff=CUTOFF)
        forged = copy.deepcopy(new)
        forged["contracts"][0]["probabilities"]["win"] += .001
        with self.assertRaisesRegex(gate.AdmissionError, "CONTRACT_RECEIPT_MISMATCH"):
            gate.input_gate("nfl", after, forged, self.root, True, cutoff=CUTOFF)
        forged = copy.deepcopy(new)
        forged["contracts"][0]["total_receipt"] = old["contracts"][0]["total_receipt"]
        with self.assertRaisesRegex(gate.AdmissionError, "CONTRACT_RECEIPT_MISMATCH"):
            gate.input_gate("nfl", after, forged, self.root, True, cutoff=CUTOFF)
        if target := os.getenv("SPORTS_FEATURE_CANARY_REPORT"):
            with ZipFile(SOURCES) as archive:
                frozen_location = [{**row["cross_head"], "event": row["event"]}
                                   for row in self.reconcile_original_members(archive)]
            Path(target).write_text(json.dumps(dict(scope="Synthetic intervention on archived Week 1 context",
                github_run_id=os.getenv("GITHUB_RUN_ID"), github_sha=os.getenv("GITHUB_SHA"),
                changed_features=sorted(changed), signed_feature_changes=deltas,
                total_response_sign="MEASURED_WITHOUT_DIRECTIONAL_HYPOTHESIS", arms=summaries, withdrawn_dec06_pregame_comparison=frozen_location,
                research_only=True, prospective_eligible=False),
                sort_keys=True, indent=2) + "\n")

    def test_semantic_child_binds_real_fit_and_rejects_self_consistent_forgery(self):
        from models.common.discrete_research import digest
        row, review = self.run_edition("OUT", semantic_child=True)
        identity = row["numerical_identity"]
        self.assertEqual(review["products"]["total"]["provenance"]["selected_run_id"], identity["identity_sha256"])
        identity["fitted_state_sha256"] = "c" * 64
        identity["identity_sha256"] = digest({k: v for k, v in identity.items() if k != "identity_sha256"})
        row["diagnostics"]["identity"] = identity["identity_sha256"]
        with self.assertRaisesRegex(gate.AdmissionError, "NFL_NUMERIC_RUN_ID"):
            gate.input_gate("nfl", row, review, self.root, True, cutoff=CUTOFF)

    def test_weather_intervention_cannot_mint_designation_only_receipt(self):
        with self.assertRaisesRegex(gate.AdmissionError, "DESIGNATION_ONLY_WEATHER_SCOPE"):
            self.run_edition("OUT", include_weather=True)

    def test_incomplete_or_stale_source_never_reaches_model(self):
        for kwargs, reason in ((dict(omit_home=True), "NFL_OFFICIAL_TEAM_SECTION"),
                               (dict(edition="2026-09-11T00:00:00Z"), "NFL_REPORT_EDITION_STALE")):
            with self.subTest(reason=reason), patch.object(nfl, "run", side_effect=AssertionError("model called")), \
                    self.assertRaisesRegex(gate.AdmissionError, reason):
                self.run_edition("OUT", **kwargs)

    def test_all_thirteen_frozen_missing_availability_primaries_stay_held(self):
        with ZipFile(SOURCES) as archive:
            fixtures = [f for f in csv_rows(archive, "board/games.csv") if f["league"] in {"NBA", "NHL"}]
        counts = {"nba": 0, "nhl": 0}
        self.assertEqual(len({f["event"] for f in fixtures}), 13)
        for fixture in fixtures:
            league = fixture["league"].lower()
            counts[league] += 1
            row = {"event_id": fixture["event"], "away_team": fixture["away"], "home_team": fixture["home"],
                   "model_id": fixture["model"], "forecast_status": "FORECAST_GENERATED",
                   "availability_execution": {"consumed": True}}
            with self.subTest(event=fixture["event"]), self.assertRaisesRegex(gate.AdmissionError, "CONSUMING_PRIMARY_REQUIRED"):
                gate.prewrite({"league": league, "forecasts": [row]}, self.root)
        self.assertEqual(counts, {"nba": 7, "nhl": 6})

    def test_frozen_twelve_reproduce_the_two_location_and_probability_populations(self):
        from statistics import mean
        self.assertEqual(hashlib.sha256(SOURCES.read_bytes()).hexdigest(),
                         "62818764e5d8af7613b731948e127a1684f13631b9928fc2845c1501a1758643")
        with ZipFile(SOURCES) as archive:
            rows = self.reconcile_original_members(archive)
        self.assertEqual(len({r["event"] for r in rows}), 12)
        for delta, status in ((0.1, "WITHIN_THRESHOLD"), (-4.99, "WITHIN_THRESHOLD"), (-5, "REVIEW"), (5, "REVIEW")):
            self.assertEqual(gate.total_location_check(40, 40 + delta)["status"], status)
        references = {
            "baseline": (10.0451891674, 14.4927646260, .8053228086, .3031464113),
            "designations": (-1.4909307085, 10.3853167711, .5015057399, .2556618078),
        }
        for arm, expected in references.items():
            measurements, market = [], []
            for row in rows:
                entry, oracle = row["arms"][arm], row["expected"][arm]
                actual, line = sum(row["final_score"]), entry["line"]
                observed = float(actual > line)
                self.assertNotEqual(actual, line)
                self.assertEqual(entry["law_push"], 0)
                self.assertAlmostEqual(entry["law_win"] + entry["law_loss"], 1)
                signed = entry["mean"] - actual
                brier = (entry["law_win"] - observed) ** 2
                market_brier = (entry["market_no_vig"] - observed) ** 2
                with self.subTest(arm=arm, event=row["event"]):
                    for a, b in ((line, oracle["line"]), (entry["mean"], oracle["mean_total"]),
                                 (entry["law_win"], oracle["over_win_p"]), (signed, oracle["mean_error"]),
                                 (abs(signed), abs(oracle["mean_error"])), (brier, oracle["brier_over_decisive"]),
                                 (market_brier, oracle["market_brier_decisive"])):
                        self.assertAlmostEqual(a, b, delta=1e-9)
                measurements.append((signed, abs(signed), entry["law_win"], brier))
                market.append(market_brier)
            for actual, target in zip(map(mean, zip(*measurements)), expected, strict=True):
                self.assertAlmostEqual(actual, target, delta=1e-9)
            self.assertAlmostEqual(mean(market), .2480392333, delta=1e-9)


    def reconcile_original_members(self, archive):
        # Inputs and original products are joined to an independently dated postgame file.
        member = "scoring/nfl-scenarios.csv"
        self.assertEqual(hashlib.sha256(archive.read(member)).hexdigest(),
                         "990a1f701282fc04363c4bc33454193849a68679fe80892d9acd795a2ad4afd2")
        arms = ("baseline", "designations")
        expected = {(r["event"], r["arm"]): r for r in csv_rows(archive, member) if r["arm"] in arms}
        self.assertEqual(len(expected), 24)
        finals = {r["event_id"]: r for r in csv_rows(archive, "results/final-results.csv")}
        scenario = {r["event"]: r for r in json.loads(archive.read("NFL/fresh-board/personnel-scenario.json"))}
        contracts = {}
        sources = (csv_rows(archive, "board/contracts.csv"), json.loads(archive.read("NFL/fresh-board/personnel-products.json")))
        for arm, records in zip(arms, sources, strict=True):
            for entry in records:
                if entry["league"] == "NFL" and entry["market"] == "TOTAL" and entry["side"] == "over":
                    key = entry["event"], arm
                    self.assertNotIn(key, contracts)
                    contracts[key] = entry
        self.assertEqual(contracts.keys(), expected.keys())
        raw = archive.read("NFL/official-designations.team-sections.html")
        original_hashes = json.loads(archive.read("extraction.json"))["original_sha256"]
        for member in ("board/games.csv", "board/contracts.csv", "NFL/fresh-board/personnel-products.json",
                       "NFL/official-designations.receipt.json", "scoring/nfl-scenarios.csv", "results/final-results.csv"):
            self.assertEqual(hashlib.sha256(archive.read(member)).hexdigest(), original_hashes[member])
        if raw_path := os.getenv("SPORTS_DEC06_OFFICIAL_RAW"):
            raw = Path(raw_path).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), original_hashes["NFL/official-designations.raw"])
        edition = official.issued_at(raw)
        receipt = json.loads(archive.read("NFL/official-designations.receipt.json"))
        self.assertEqual(receipt["sha256"], original_hashes["NFL/official-designations.raw"])
        self.assertEqual(receipt["status"], 200)
        self.assertEqual(edition, "2026-12-05T22:01:00Z")
        rows = []
        for game in csv_rows(archive, "board/games.csv"):
            if game["league"] != "NFL":
                continue
            eid = game["event"]
            situation = scenario[eid]
            self.assertEqual(situation["game_designations_source"], receipt)
            cutoff = gate.stamp(game["cutoff"])
            self.assertLessEqual(gate.stamp(edition), gate.stamp(receipt["fetched_utc"]))
            self.assertLessEqual(gate.stamp(receipt["fetched_utc"]), cutoff)
            self.assertLessEqual(cutoff - gate.stamp(edition), gate.NFL_EDITION_TTL)
            self.assertLessEqual(cutoff - gate.stamp(receipt["fetched_utc"]), gate.CAPTURE_TTL)
            self.assertLess(cutoff, gate.stamp(situation["created"]))
            self.assertLess(gate.stamp(situation["created"]), gate.stamp(game["start"]))
            parent = json.loads(archive.read("NFL/fresh-board/child-inputs/parents/" + eid.split(":")[1] + ".json"))
            self.assertEqual(parent["identity"], situation["reference"])
            self.assertEqual(parent["model_id"], game["model"])
            self.assertEqual((game["model"], situation["model"]), (gate.QB_DIRECT, gate.COMBINED))
            self.assertEqual([parent["features"][name] for name in ("temperature_f", "wind_mph", "weather_missing")],
                             [None, None, 1.0])
            self.assertEqual(parent["prediction"]["total_points"], float(game["direct_total"]))
            location = gate.total_location_check(parent["prediction"]["total_points"], float(game["total_mean"]))
            self.assertEqual(location["status"], "REVIEW")
            self.assertGreater(location["law_minus_qb_points"], 11)
            self.assertAlmostEqual(location["law_minus_qb_points"],
                                   float(expected[eid, "baseline"]["mean_total"]) - float(game["direct_total"]), delta=1e-9)
            self.assertEqual(set(situation["designations"]), {parent["event"]["home_team"], parent["event"]["away_team"]})
            for team, dated_players in situation["designations"].items():
                parsed = official.decode(raw, team, {"week": 13, "season": 2026}, receipt["url"], edition)
                self.assertEqual(parsed, dated_players)
            if (game["away_abbr"], game["home_abbr"]) == ("HOU", "PIT"):
                self.assertEqual(situation["final_inactives"]["status"], "PENDING")
                self.assertIsNone(situation["final_inactives_source"])
            final = finals[eid]
            self.assertEqual((final["home"], final["away"], final["final"]), (game["home"], game["away"], "True"))
            row = {"event": eid, "cross_head": location, "final_score": [int(final["away_score"]), int(final["home_score"])],
                   "expected": {}, "arms": {}}
            for arm in arms:
                original = contracts[eid, arm]
                row["arms"][arm] = {key: float(original[key]) for key in ("law_win", "law_loss", "law_push", "market_no_vig", "line")}
                row["arms"][arm]["mean"] = situation["total_mean"] if arm == "designations" else float(game["total_mean"])
                row["expected"][arm] = {k: float(expected[eid, arm][k]) for k in (
                    "line", "over_win_p", "mean_total", "mean_error", "brier_over_decisive", "market_brier_decisive")}
            rows.append(row)
        return rows
