"""Source coverage, native control identity, absent heads and line admissibility."""
from collections import Counter
from datetime import datetime
import unittest

from pipelines.cards.close_benchmark_source import CFB_MODELS
from research import form_matchup_cfb as adapter


class CollegeFootballArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.games = adapter.load_sources()

    def test_all_scheduled_subdivisions_survive_missing_controls(self):
        sample = [r for r in self.games if r["season"] == "2026"]
        self.assertEqual(Counter(r["scope"] for r in sample), {
            "fbs/fbs":388, "fbs/fcs":122, "ESPN_FCS_GROUP_SUPPLEMENT":420})
        self.assertTrue(all(not r["models"] for r in sample if r["scope"] != "fbs/fbs"))
        self.assertEqual(len(set(r["event_id"] for r in self.games)),len(self.games))
        self.assertTrue(all(datetime.fromisoformat(r["history_before_utc"]) < datetime.fromisoformat(r["start_utc"])
                            for r in self.games))

    def test_exact_parents_and_supported_heads(self):
        game=next(r for r in self.games if r["event_id"]=="CFB:401754528")
        self.assertAlmostEqual(game["models"][CFB_MODELS[0]]["p"],0.7278506987739036)
        self.assertIsNone(game["models"][CFB_MODELS[0]]["total"])
        self.assertAlmostEqual(game["models"][CFB_MODELS[2]]["total"],57.61499427166226)
        self.assertIsNone(game["models"][adapter.FIXED_ID]["p"])
        self.assertAlmostEqual(game["models"][adapter.FIXED_ID]["margin"],9.987881250774848)

    def test_uncertified_integer_handicaps_are_retained_separately(self):
        self.assertTrue(any("recorded_home_spread" in r for r in self.games))
        self.assertTrue(all(r["home_spread"] is None for r in self.games if "recorded_home_spread" in r))
        self.assertFalse(any(r["home_spread"] is not None and float(r["home_spread"]).is_integer()
                             for r in self.games))


class CollegeFootballDistributionArchive(unittest.TestCase):
    def test_fitted_laws_use_only_completed_residual_season(self):
        import gzip
        import json
        from copy import deepcopy
        phases=json.loads(gzip.decompress(adapter._pinned(adapter.ROOT / adapter.FIXED)))
        self.assertEqual({k:len(v) for k,v in phases.items()}, {"residual":698,"calibration":713,"evaluation":714})
        for variant in ("empirical","conditional_scale"):
            path=adapter.shared.REPLAY / "cfb" / ("margin_" + variant + ".json")
            law=json.loads(adapter._pinned(path))
            adapter.validate_child_fit(law,phases)
            wrong=deepcopy(law)
            wrong["fit_as_of_utc"]="2025-01-01T00:00:00+00:00"
            with self.assertRaisesRegex(ValueError, "chronology"):
                adapter.validate_child_fit(wrong,phases)
            shifted=deepcopy(law)
            shifted["training_event_ids"][0]=phases["evaluation"][0]["event_id"]
            with self.assertRaisesRegex(ValueError, "membership"):
                adapter.validate_child_fit(shifted,phases)


class OpenerCensus(unittest.TestCase):
    def test_native_benchmark_cohort_includes_postseason(self):
        import io
        import pyarrow.parquet as pq
        archive=pq.read_table(io.BytesIO(adapter._pinned(adapter.ROOT / adapter.ARCHIVED_OOF)),
                              columns=["season","week","game_id"]).to_pylist()
        week_one = {str(r["game_id"]) for r in archive if r["week"]==1}
        year = {str(r["game_id"]) for r in archive if r["week"]==1 and r["season"]==2025}
        games = {r["event_id"][4:] for r in adapter.load_sources() if r["season"]=="2025"}
        self.assertEqual((len(week_one),len(year),len(year & games)), (758,94,48))
