import math
import statistics
import tempfile
from pathlib import Path
import unittest

from pipelines.cards import nfl_historical_benchmark as n


class HistoricalNFLBenchmarkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table = n.historical_rows()
        cls.games = n._verified_csv(n.SCHEDULE, n.SCHEDULE_SHA)
        cls.forecasts = n._verified_csv(n.OOF, n.OOF_SHA)

    def fixture(self):
        game_id = self.games[0]["game_id"]
        return ([r.copy() for r in self.games if r["game_id"] == game_id],
                [r.copy() for r in self.forecasts if r["game_id"] == game_id])

    def test_real_census_and_separate_point_only_products(self):
        rows = self.table
        self.assertEqual(len(rows), 2448)
        self.assertEqual(len({(r["game_id"], r["market"]) for r in rows}), 2448)
        self.assertEqual({r["source_index"] for r in rows}, set(range(2448)))
        self.assertEqual({r["season"] for r in rows}, {2023, 2024, 2025})
        for r in rows:
            self.assertIsNone(r["p_novig_close"])
            self.assertIsNone(r["line_at_cutoff"])
            self.assertIsNone(r["clv_pp"])
            self.assertIsNone(r["push_flag"])
            self.assertFalse(r["draw_artifact_verified"])
            if r["market"] != "moneyline":
                self.assertTrue(math.isfinite(r["oof_point"]))
                self.assertIsNone(r["reference_p_model"])

    def test_decisive_population_and_score(self):
        rows = [r for r in self.table if r["market"]=="moneyline"]
        decisive = [r for r in rows if r["reference_outcome"] is not None]
        self.assertEqual(len(decisive), 815)
        self.assertEqual([r["game_id"] for r in rows if r["reference_status"] == "TIED_GAME"], ["2025_04_GB_DAL"])
        for key,expected in (("reference_p_model",.2218855178073547),("reference_p_market",.21033448921692602)):
            loss = statistics.mean((r[key] - r["reference_outcome"])**2 for r in decisive)
            self.assertAlmostEqual(loss,expected)

    def test_published_line_direction_and_refund_is_not_assumed(self):
        rows, oof = self.fixture()
        spread = next(r for r in rows if r["market"] == "spread")
        spread["raw_line"] = str(float(oof[0]["home_margin"]))
        out = next(r for r in n._join(rows,oof) if r["market"] == "spread")
        self.assertTrue(out["recorded_line_arithmetic_push"])
        self.assertEqual(out["recorded_line"],-float(spread["raw_line"]))
        self.assertIsNone(out["push_flag"])

    def test_ambiguous_forecast_keys_or_model_are_rejected(self):
        g,f = self.fixture()
        with self.assertRaisesRegex(ValueError,"DUPLICATE_GAME_ID"):
            n._join(g,f+f)
        f[0]["arm"] = "elo"
        with self.assertRaisesRegex(ValueError,"ORIENTATION_OR_SCOPE_MISMATCH"):
            n._join(g,f)

    def test_missing_or_disputed_scope_is_rejected(self):
        g,f = self.fixture()
        with self.assertRaisesRegex(ValueError,"MARKET_CENSUS_MISMATCH"):
            n._join(g[:-1],f)
        g[1]["home_team"]=g[1]["away_team"]
        with self.assertRaisesRegex(ValueError,"MARKET_EVENT_BINDING_MISMATCH"):
            n._join(g,f)
        g,f = self.fixture()
        f[0]["total_points"] = str(float(f[0]["total_points"])+2)
        with self.assertRaisesRegex(ValueError,"RESULT_OR_EVENT_ID_MISMATCH"):
            n._join(g,f)

    def test_no_self_enrollment_of_filenames_or_invalid_prices(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/n.SCHEDULE.name
            p.write_text("same name, other bytes")
            with self.assertRaisesRegex(ValueError,"HASH_MISMATCH"):
                n._verified_csv(p,n.SCHEDULE_SHA)
        with self.assertRaisesRegex(ValueError,"INVALID_RECORDED_ODDS"):
            n._nv("nan",-120)

    def test_home_prior_uses_only_training_seasons_and_decisions(self):
        rows = [dict(season="2022",game_type="REG",game_id="2022_home",home_score="23",away_score="10"),
                dict(season="2021",game_type="REG",game_id="2021_away",home_score="13",away_score="14"),
                dict(season="2021",game_type="REG",game_id="2021_tie",home_score="13",away_score="13")]
        base = n._prior_from_games(rows)
        # Out-of-window and postseason records need no score fields: they must
        # be removed prior to reading outcomes.
        self.assertEqual(base,n._prior_from_games(rows+[dict(season="2023",game_type="REG"),
                                                        dict(season="2022",game_type="POST"),
                                                        dict(season="1998",game_type="REG")]))
        self.assertEqual((base["decisive_games"],base["ties"],base["p_home"]),(2,1,.5))
        with self.assertRaisesRegex(ValueError,"TRAIN_GAME_ID"):
            n._prior_from_games(rows+rows)

    def test_frozen_naive_prior_is_scoped_and_scored_on_the_same_events(self):
        from hashlib import sha256
        self.assertEqual(sha256(n.PRIOR_RECEIPT.read_bytes()).hexdigest(), n.PRIOR_SHA)
        prior = n._prior()
        self.assertEqual((prior["observed_home_wins"],prior["decisive_games"],prior["ties"]),(3463,6137,14))
        matched = [r for r in self.table if r["reference_outcome"] is not None]
        loss = statistics.mean((r["naive_prior_p_home"]-r["reference_outcome"])**2 for r in matched)
        self.assertAlmostEqual(loss, .24868990554121695)
        self.assertTrue(all(r["naive_prior_p_home"] is None for r in self.table if r["market"]!="moneyline"))
