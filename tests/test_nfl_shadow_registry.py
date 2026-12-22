from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from scripts import nfl_shadow_registry as registry


ROOT = Path(__file__).resolve().parents[1]


class OfflineRegistryTests(TestCase):
    def test_lookup_is_offline_only(self):
        entry = registry.lookup(ROOT)
        self.assertEqual(entry["role"], "REGULAR_SEASON_OFFLINE_SHADOW")
        self.assertEqual(entry["forecast_authority"], "NONE")
        self.assertEqual(entry["promotion"], "NO_PROMOTE")
        self.assertEqual(entry["official_units"], 0)
        for field in ("action_authority", "publication_eligible", "market_overlay",
                      "prospective_paper_armed", "live_authority", "default_eligible"):
            self.assertIs(entry[field], False)
        for source in entry["resolved_sources"].values():
            self.assertTrue((ROOT/source).is_file() and source.endswith(".txt"))

    def test_rejected_model_not_registered(self):
        with self.assertRaises(KeyError):
            registry.lookup(ROOT, "nfl.rs.epa_logit_ridge.v0_1.shadow")

    def test_source_tampering_and_default_collision_fail(self):
        original = Path.read_bytes
        for suffix in ("nfl_regular_model.py.txt", "defaults_v1.json"):
            def tamper(path):
                raw = original(path)
                if path.name == suffix:
                    if suffix.endswith(".txt"):
                        return raw + b"\n"
                    return raw.replace(b"nfl.integrated_context.qb.v1.research",
                                       registry.MODEL_ID.encode())
                return raw
            with patch.object(Path, "read_bytes", tamper), self.assertRaises(ValueError):
                registry.lookup(ROOT)
