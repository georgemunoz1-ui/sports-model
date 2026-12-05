import json
import unittest
from pathlib import Path
from scripts.rolling_external_review import paired, review


class ExternalReviewTest(unittest.TestCase):
    def test_first_slate(self):
        path = Path(__file__).resolve().parents[1] / "data/research/external_review/2026-11-30.json"
        rows = json.loads(path.read_text())["rows"]
        cells = review(rows)["cells"]
        self.assertEqual(sum(c["matched_games"] for c in cells if c["comparator"]=="external"),23)
        self.assertEqual(sum(c["matched_games"] for c in cells if c["comparator"]=="price"),67)
        self.assertTrue(all(c["brier"]["se"] is None for c in cells))
        nba = next(c for c in cells if (c["league"],c["market"],c["comparator"])==("NBA","total","price"))
        self.assertAlmostEqual(nba["shrink_mae"]["0.5"],13.045,places=2)
        with self.assertRaises(ValueError):
            review(rows+rows[:1])

    def test_clusters(self):
        result = paired([("a",1),("a",1),("b",3),("b",3)])
        self.assertAlmostEqual(result["se"],1)
        self.assertAlmostEqual(result["t"],2)
        self.assertAlmostEqual(result["mde"],2.801585,places=5)


class ExternalBlendTest(unittest.TestCase):
    @staticmethod
    def row(day, p=.8, external_p=.4, grade="W"):
        date = f"2026-12-{day:02}"
        clock = date + "T12:00:00Z"
        return dict(slate=date, event=f"CBB:{day}", league="CBB", market="moneyline",
                    grade=grade, line=None, p=p, model="M", side="home", scope="local",
                    decision_cutoff=clock, frozen=clock, start=date+"T15:00:00Z",
                    result_observed=date+"T17:00:00Z", final_status="OFFICIAL",
                    result_sha256="c"*64, market_input=False, forecast_sha256="a"*64,
                    phase="pregame", settlement="FULL_GAME_INCLUDING_OVERTIME",
                    external=dict(provider="external", observed=clock, retrieved=clock,
                                  source_sha256="b"*64, line=None, kind="external_forecast",
                                  market_input=False, p=external_p),
                    price=dict(provider="book", p=.99, observed=clock, line=None),
                    point=None)

    def test_only_prior_available_outcomes_choose_weight(self):
        from scripts.rolling_external_review import external_ml_holdout
        first = self.row(1)
        delayed = dict(self.row(2, grade="L"), result_observed="2026-12-04T00:00:00Z")
        third = self.row(3, p=.6, external_p=.2, grade="L")
        mirror = dict(third, side="away", grade="W", p=.4, external=dict(third["external"], p=.8))
        rows = [delayed, mirror, third, first]
        cell, = external_ml_holdout(rows)["comparisons"]
        self.assertEqual(cell["matched_events"], 3)
        self.assertEqual(cell["heldout_events"], 2)
        self.assertEqual(cell["folds"][1]["weight_model_b"], 0)
        self.assertEqual(cell["folds"][1]["training_contracts"], 1)
        self.assertAlmostEqual(cell["folds"][1]["brier"], .36)
        self.assertAlmostEqual(cell["folds"][1]["model_b_brier"], .04)
        self.assertEqual(external_ml_holdout(rows), external_ml_holdout([dict(r,price={}) for r in rows]))

    def test_ineligible_provenance_does_not_train_or_score(self):
        from scripts.rolling_external_review import external_ml_holdout
        row = self.row(1)
        for patch in ({"market_input":True}, {"result_observed":None}, {"scope":""},
                      {"final_status":"community_reported"}, {"forecast_sha256":""},
                      {"phase":"live"}, {"settlement":"REGULATION"}):
            result = external_ml_holdout([dict(row, **patch)])
            self.assertEqual(result["comparisons"], [])
            self.assertEqual(sum(result["excluded_rows"].values()), 1)
        for patch in ({"kind":"price"}, {"source_sha256":""}, {"market_input":None},
                      {"retrieved":"2026-12-01T12:01:00Z"}):
            self.assertEqual(external_ml_holdout([dict(row,external=dict(row["external"], **patch))])["comparisons"], [])

    def test_no_cross_cohort_fit_and_predecision_comparisons(self):
        from scripts.rolling_external_review import external_ml_holdout
        first = dict(self.row(1), cohort="local")
        second = dict(self.row(2), cohort="hosted")
        cells = external_ml_holdout([first, second])["comparisons"]
        self.assertEqual(len(cells), 2)
        self.assertTrue(all(c["heldout_events"] == 0 for c in cells))
        late = dict(second, external=dict(second["external"], retrieved="2026-12-02T12:20:00Z"))
        cell = next(c for c in review([late])["cells"] if c["comparator"] == "external")
        self.assertEqual(cell["matched_contracts"], 0)
        self.assertEqual(cell["exclusions"]["comparator retrieval outside eligible window"], 1)

    def test_two_external_providers_for_one_exported_contract(self):
        from pipelines.cards.rolling_rows import export
        from scripts.rolling_external_review import external_ml_holdout

        data = self.row(2)
        quote = dict(product="moneyline", settlement=data["settlement"], side="HOME", line=None,
                     observed=data["decision_cutoff"], retrieved=data["decision_cutoff"],
                     source_sha256="d"*64, provider="book", american_odds=110)
        comparisons = [dict(quote, kind="external_forecast", provider=provider, source_sha256=digest*64,
                            market_input=False, p_decisive=.65) for provider, digest in [("A", "a"), ("B", "b")]]
        report = dict(league="cbb", phase="pregame", slate=data["slate"], created_at_utc=data["frozen"],
                      parent_card_sha256=data["forecast_sha256"],
                      rows=[dict(event_id=data["event"], model_id="M", market_input=False, cohort="local",
                                 start=data["start"], contracts=[dict(snapshot=quote)], comparisons=comparisons)])
        grades = dict(contracts=[dict(event_id=data["event"], model="M", grade="win", snapshot=quote,
                                      probabilities=dict(win=.7, loss=.3), result_sha256=data["result_sha256"])],
                      point_errors=[], scenarios=[])
        finals = dict(results=[dict(event_id=data["event"], settlement=data["settlement"],
                                    observed=data["result_observed"], final_status="OFFICIAL")])
        rows = export(report, grades, finals)
        self.assertEqual(len(rows), 1)
        cells = review(rows)["cells"]
        self.assertEqual(sum(c["comparator"] == "price" for c in cells), 1)
        self.assertEqual({c["provider"]:c["matched_contracts"] for c in cells if c["comparator"] == "external"},
                         {"A":1, "B":1})
        self.assertEqual({c["provider_b"]:c["matched_events"] for c in external_ml_holdout(rows)["comparisons"]},
                         {"A":1, "B":1})
