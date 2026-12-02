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
