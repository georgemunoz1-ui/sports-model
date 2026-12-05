import copy
import unittest
from pipelines.cards.forecast_review import build
from scripts.settle_forecast_review import grade
from scripts.rolling_external_review import model_comparisons


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.start = "2099-12-01T16:00:00Z"
        self.cutoff = "2026-12-01T14:00:00Z"
        self.law = "FULL_GAME_INCLUDING_OVERTIME"
        self.row = dict(
            event_id="CBB:1",
            start_time_utc=self.start,
            home_team="H",
            away_team="A",
            p_home_win=0.7,
            forecast_status="FORECAST_GENERATED",
            model_id="test",
            settlement=self.law,
            distributions={
                "margin": {"support": [-2, 3, 4], "masses": [0.3, 0.4, 0.3]},
                "total": {"support": [142, 150], "masses": [0.6, 0.4]},
            },
        )
        self.card = dict(
            league="CBB",
            as_of_utc=self.cutoff,
            generated_at_utc=self.cutoff,
            forecasts=[self.row],
        )
        self.quote = dict(
            kind="contract",
            side="AWAY",
            line=3.0,
            product="margin",
            settlement=self.law,
            event_start=self.start,
            home="H",
            away="A",
            observed=self.cutoff,
            retrieved=self.cutoff,
            provider="test",
            source_sha256="a" * 64,
        )
        self.ctx = dict(league="CBB", phase="pregame", events={"CBB:1": [self.quote]})

    def test_two_external_providers_for_one_exported_contract(self):
        from pipelines.cards.rolling_rows import export
        from scripts.rolling_external_review import external_ml_holdout, review

        data = dict(slate="2026-12-02", event="CBB:2", settlement=self.law,
                    decision_cutoff="2026-12-02T12:00:00Z", frozen="2026-12-02T12:00:00Z",
                    start="2026-12-02T15:00:00Z", result_observed="2026-12-02T17:00:00Z",
                    forecast_sha256="a" * 64, result_sha256="c" * 64)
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

    def test_away_handicap_push_and_settlement(self):
        board = build(self.card, context=self.ctx)
        p = board["rows"][0]["contracts"][0]["probabilities"]
        self.assertEqual([p[s] for s in ("win", "push", "loss")], [0.3, 0.4, 0.3])
        f = dict(
            event_id="CBB:1",
            settlement=self.law,
            status="FINAL",
            home="H",
            away="A",
            start=self.start,
            observed="2099-12-01T18:00:00Z",
            home_score=75,
            away_score=72,
            source_sha256="b" * 64,
        )
        result = grade(board, dict(league="CBB", results=[f]))
        self.assertEqual(result["contracts"][0]["grade"], "push")
        self.assertIsNone(result["contracts"][0]["decisive_brier"])
        self.assertEqual(len(result["point_errors"]), 2)
        self.assertEqual(result["contracts"][0]["direction_status"], "TIE_NO_DIRECTION")
        self.assertAlmostEqual(result["contracts"][0]["half_classsum_brier"], 0.27)
        self.assertEqual(result["contracts"][0]["final_status"], "UNSPECIFIED_LEGACY")
        margin = next(p for p in result["point_errors"] if p["product"] == "margin")
        self.assertAlmostEqual(margin["crps"], 0.54)
        self.assertAlmostEqual(margin["pit_lower"], 0.3)
        self.assertAlmostEqual(margin["pit_upper"], 0.7)
        self.assertEqual((margin["interval90_lower"], margin["interval90_upper"]), (-2, 4))
        self.assertTrue(margin["interval90_hit"])
        at_tip = grade(board, dict(league="CBB", results=[dict(f, observed=self.start)]))
        self.assertFalse(at_tip["contracts"])
        self.assertFalse(at_tip["point_errors"])

    def test_provisional_final_is_visible_only_in_exclusions(self):
        board = build(self.card, context=self.ctx)
        f = dict(
            event_id="CBB:1", settlement=self.law, status="FINAL",
            home="H", away="A", start=self.start, observed="2099-12-01T18:00:00Z",
            home_score=78, away_score=70, source_sha256="b" * 64,
            final_status="FINAL_PROVISIONAL_COMMUNITY",
        )

        def settle(*results):
            return grade(board, dict(league="CBB", results=results))

        excluded = settle(f)
        self.assertFalse(excluded["contracts"] or excluded["winner_grades"] or excluded["point_errors"])
        self.assertEqual(len(excluded["exclusions"]), 1)
        reason = excluded["exclusions"][0]
        self.assertEqual(reason["reason"], "FINAL_PROVENANCE_INELIGIBLE")
        self.assertEqual(reason["final_status"], f["final_status"])
        official = dict(f, final_status="FINAL_PUBLIC_DIAGNOSTIC")
        with self.assertRaisesRegex(ValueError, "DUPLICATE_RESULT"):
            settle(f, official)
        successor = settle(official)
        self.assertEqual(successor["contracts"][0]["grade"], "loss")
        self.assertEqual(successor["contracts"][0]["direction_status"], "TIE_NO_DIRECTION")
        for row in [*successor["contracts"], *successor["winner_grades"], *successor["point_errors"]]:
            self.assertEqual(row["final_status"], official["final_status"])
            self.assertEqual(row["result_observed"], official["observed"])
            self.assertNotEqual(reason["result_receipt_sha256"], row["result_receipt_sha256"])

    def test_late_quote_does_not_change_forecast(self):
        self.quote["retrieved"] = "2026-12-01T14:01:00Z"
        row = build(self.card, context=self.ctx)["rows"][0]
        self.assertEqual(row["contracts"], [])
        self.assertEqual(row["exclusions"][0]["reason"], "INPUT_CLOCK_ORDER")
        self.assertEqual(row["products"], build(self.card)["rows"][0]["products"])

    def test_scope_and_alt_lines(self):
        a = dict(
            league="NBA",
            event="1",
            market="spread",
            settlement="FULL_GAME_OT",
            scope="research",
            phase="pregame",
            decision_cutoff=self.cutoff,
            frozen=self.cutoff,
            start=self.start,
            slate="2026-12-01",
            model="a",
            side="home",
            line=-3.5,
            grade="L",
            p=0.6,
        )
        b = dict(a, model="b", side="away", line=3.5, grade="W", p=0.51)
        self.assertEqual(model_comparisons([a, b])[0]["games"], 1)
        for change in [
            dict(line=4.5),
            dict(phase="live"),
            dict(settlement="regulation"),
            dict(scope="quarantine"),
        ]:
            self.assertEqual(model_comparisons([a, dict(b, **change)]), [])

    def test_missing_law_other_sports(self):
        for lg in ("MLB", "NFL", "WNBA", "MLS", "NBA", "NHL", "CFB"):
            board = build(dict(self.card, league=lg))
            self.assertFalse(board["action_authority"])
            self.assertIn("distribution_unavailable", board["rows"][0])

    def test_wnba_replays_separate_measured_residual_banks(self):
        row = dict(
            self.row,
            model_id="wnba.rs.ff7_logit_ridge.v1_0.shadow",
            diagnostics={"home_margin": 3.5, "total": 157.0},
        )
        out = build(dict(self.card, league="wnba", forecasts=[row]))["rows"][0]
        self.assertEqual(set(out["products"]), {"margin", "total"})
        for law in out["products"].values():
            self.assertAlmostEqual(sum(law["masses"]), 1.0)

    def test_nba_scenario_receipt(self):
        from models.common.discrete_research import digest

        snapshot = dict(
            event_id="CBB:1",
            home_team="H",
            away_team="A",
            home_adj_ortg=105.0,
            home_adj_drtg=100.0,
            away_adj_ortg=100.0,
            away_adj_drtg=110.0,
            home_pace=100.0,
            away_pace=100.0,
            home_availability_epm_per100=0.0,
            away_availability_epm_per100=0.0,
            defensive_rating_semantics="POINTS_ALLOWED_PER_100_POSSESSIONS",
        )
        fit = dict(
            fit_required=False,
            parameters=dict(
                league_ortg=100.0,
                home_court_points_per100=0.0,
                pace_sd=1.0,
                shared_eff_sd=1.0,
                team_eff_sd=10.0,
                margin_logistic_scale=10.0,
            ),
        )
        rec = dict(
            self.quote,
            kind="nba_possession_scenario",
            fit=fit,
            snapshot=snapshot,
            fit_available=self.cutoff,
            fit_sha256=digest(fit),
        )
        board = build(
            dict(self.card, league="nba"),
            context=dict(self.ctx, league="nba", events={"CBB:1": [rec]}),
        )
        result = board["rows"][0]["scenarios"][0]["result"]
        self.assertEqual(result["simulation"]["count"], 150000)
        self.assertGreater(result["home_score_mean"], result["away_score_mean"])

    def test_possession_and_scoring_residuals_match_actual_contract(self):
        from models.common.discrete_research import digest

        base = dict(
            projected_possessions=70,
            division_average=100,
            home_offense=100,
            away_offense=100,
            home_defense=100,
            away_defense=100,
        )
        old = dict(
            base,
            league="cbb",
            event_id="older",
            settlement=self.law,
            forecast_frozen="2026-10-02T00:00:00Z",
            start="2026-10-02T01:00:00Z",
            final_observed="2026-10-02T04:00:00Z",
            forecast_sha256="a" * 64,
            final_sha256="b" * 64,
            final_possessions_per_team=75,
            final_total=150,
        )
        r = dict(
            self.quote,
            **base,
            history=[old],
            history_sha256=digest([old]),
            kind="cbb_pace_scoring_scenario",
        )
        q = dict(self.quote, product="total", line=149.5, side="OVER")
        self.ctx["events"]["CBB:1"] = [r, q]
        item = build(self.card, context=self.ctx)["rows"][0]
        self.assertEqual(
            item["scenarios"][0]["contracts"][0]["probabilities"]["win"], 1
        )
        old["final_observed"] = self.start
        r["history_sha256"] = digest([old])
        self.assertIn(
            "CBB_HISTORY_CLOCK",
            str(build(self.card, context=self.ctx)["rows"][0]["exclusions"]),
        )

    def test_live_separate_grade_requires_final_horn_after_freeze(self):
        from models.common.discrete_research import digest
        from datetime import datetime, timezone

        start = "2026-10-01T17:00:00Z"
        obs = "2026-10-01T18:00:00Z"
        card = dict(
            self.card, forecasts=[dict(self.row, start_time_utc=start)], as_of_utc=start
        )
        state = dict(
            period=2,
            seconds_left_in_period=600,
            possession="HOME",
            home_team_fouls=1,
            away_team_fouls=2,
            home_rotation_state="starters",
            away_rotation_state="mixed",
            home_score=60,
            away_score=59,
        )
        old = dict(
            event_id="old",
            league="cbb",
            state=state,
            start="2026-09-30T15:00:00Z",
            observed="2026-09-30T16:00:00Z",
            final_observed="2026-09-30T17:00:00Z",
            state_sha256="a" * 64,
            final_sha256="b" * 64,
            settlement=self.law,
            final_home_score=76,
            final_away_score=73,
        )
        q = dict(self.quote, event_start=start, observed=obs, retrieved=obs)
        rec = dict(
            q,
            kind="live_state_scenario",
            state=state,
            history=[old],
            history_sha256=digest([old]),
        )
        ctx = dict(self.ctx, phase="live", as_of_utc=obs, events={"CBB:1": [q, rec]})
        board = build(card, context=ctx, phase="live")
        self.assertFalse(board["rows"][0]["contracts"])
        scenario = board["rows"][0]["scenarios"][0]
        self.assertEqual(scenario["result"]["matched_games"], 1)
        self.assertEqual(scenario["contracts"][0]["probabilities"]["push"], 1)
        final = dict(
            event_id="CBB:1",
            status="FINAL",
            settlement=self.law,
            home="H",
            away="A",
            start=start,
            observed=self.start,
            home_score=76,
            away_score=73,
            ended_at=obs,
            source_sha256="a" * 64,
        )

        def settled():
            return grade(board, dict(league="cbb", results=[final]))["scenarios"][0][
                "grades"
            ]

        self.assertFalse(settled()["point_errors"])
        board["created_at_utc"] = obs
        final["ended_at"] = "2026-10-01T19:00:00Z"
        self.assertEqual(len(settled()["point_errors"]), 2)
        self.assertEqual(settled()["winner_grades"][0]["brier"], 0)

    def test_scoreboard_numeric_text_including_signed_lines_and_totals(self):
        from pipelines.cards.forecast_review import scoreboard_context

        def side(line, odds):
            return {"close": dict(line=line, odds=odds)}

        odds = dict(
            provider={"name": "test"},
            pointSpread=dict(home=side("-3.5", "-110"), away=side("+3.5", "-110")),
            total=dict(over=side("o147.5", "-111"), under=side("u147.5", "-109")),
        )
        teams = [dict(id="1", homeAway="home"), dict(id="2", homeAway="away")]
        raw = dict(
            date=self.start,
            status={"type": {"state": "pre"}},
            competitions=[dict(competitors=teams, odds=[odds])],
        )
        record = dict(event=raw, source_sha256="a" * 64, retrieved_at_utc=self.cutoff)
        event = dict(self.row, home_id="1", away_id="2")
        quotes = scoreboard_context("cbb", {"1": record}, [event])["events"]["CBB:1"]
        self.assertEqual(
            [(q["side"], q["line"]) for q in quotes],
            [("HOME", -3.5), ("AWAY", 3.5), ("OVER", 147.5), ("UNDER", 147.5)],
        )

    def test_frozen_contracts_to_rolling_comparator(self):
        from pipelines.cards.rolling_rows import export
        from scripts.rolling_external_review import review

        self.quote.update(american_odds=-110, line=3.5)
        other = dict(self.quote, side="HOME", line=-3.5)
        self.ctx["events"]["CBB:1"].append(other)
        board = build(self.card, context=self.ctx)
        f = dict(
            event_id="CBB:1",
            settlement=self.law,
            status="FINAL",
            home="H",
            away="A",
            start=self.start,
            observed="2099-12-01T19:00:00Z",
            home_score=77,
            away_score=73,
            source_sha256="a" * 64,
        )
        finals = dict(league="cbb", results=[f])
        rows = export(board, grade(board, finals), finals)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["price"]["p"], 0.5)
        self.assertEqual(sum(x["matched_contracts"] for x in review(rows)["cells"]), 2)

    def test_ensemble_uses_only_known_earlier_outcomes(self):
        from scripts.rolling_external_review import ensemble_holdout

        rows = [
            ("A", 2, 9, 0.2, 0.8, 1),
            ("B", 4, 5, 0.8, 0.2, 1),
            ("C", 7, 8, 0.5, 0.5, 0),
        ]
        folds = ensemble_holdout(rows)
        self.assertEqual(len(folds), 1)
        self.assertEqual(
            (folds[0]["training_contracts"], folds[0]["weight_model_b"]), (1, 0)
        )

    def test_verified_native_three_way_and_mlb_draws(self):
        from scripts.daily_card_workflow import retained_winner_probability
        import numpy as np

        row = dict(self.row, model_winner="Draw")
        mls = dict(home_goals=np.array([1, 0, 2]), away_goals=np.array([1, 1, 0]))
        self.assertAlmostEqual(retained_winner_probability("mls", mls, row, 3), 1 / 3)
        self.assertAlmostEqual(
            retained_winner_probability(
                "mlb", dict(hw=np.array([1, 0, 0])), dict(row, model_winner="A"), 3
            ),
            2 / 3,
        )

    def test_seasonal_daily_empty_scope_requires_source(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from scripts import daily_card_workflow as d

        with (
            TemporaryDirectory() as tmp,
            patch.object(d, "verify_manifest"),
            patch.object(
                d, "captured_schedule", return_value=([{"raw_sha256": "a" * 64}], {})
            ),
        ):
            for lg in ("mlb", "wnba", "mls"):
                p = Path(tmp) / lg
                result = d.shared(lg, "2026-12-01", p, p)
                self.assertEqual(result["status"], d.EMPTY_PROVIDER)
                self.assertFalse(result["independent_full_slate_census_verified"])

    def test_mls_draw_settles_and_requires_all_three_prices(self):
        from pipelines.cards.rolling_rows import export

        row = dict(
            self.row,
            diagnostics=dict(
                outcome_order=["away", "draw", "home"],
                analytic_probabilities=[0.25, 0.35, 0.40],
            ),
        )
        qs = [
            dict(
                self.quote,
                product="moneyline",
                settlement="REGULATION_90_STOPPAGE",
                line=None,
                side=s,
                american_odds=200,
            )
            for s in ("AWAY", "DRAW", "HOME")
        ]
        b = build(
            dict(self.card, league="mls", forecasts=[row]),
            context=dict(self.ctx, league="mls", events={"CBB:1": qs}),
        )
        f = dict(
            event_id="CBB:1",
            settlement=qs[0]["settlement"],
            status="FINAL",
            home="H",
            away="A",
            start=self.start,
            observed="2099-12-01T19:00:00Z",
            home_score=1,
            away_score=1,
            source_sha256="a" * 64,
        )
        finals = dict(league="mls", results=[f])
        g = grade(b, finals)
        self.assertEqual([c["grade"] for c in g["contracts"]], ["loss", "win", "loss"])
        self.assertIn("multiclass_brier", g["winner_grades"][0])
        self.assertAlmostEqual(export(b, g, finals)[1]["price"]["p"], 1 / 3)
