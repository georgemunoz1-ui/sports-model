import unittest
from collections import Counter

from research import form_matchup_nfl_fusion as source


class FusionSourceTests(unittest.TestCase):
    def test_identity_coverage_and_missing_heads(self):
        rows=source.load()
        self.assertEqual(Counter(r["season"] for r in rows), {"2021":272,"2022":271,"2023":272,"2024":272})
        test=[r for r in rows if r["season"]=="2024"]
        self.assertTrue(all(r["base_total"] is not None and 0<r["base_p"]<1 for r in test))
        self.assertTrue(all(set(r["models"])==set(source.ALTERNATE_IDS) for r in test))
        self.assertTrue(all(v["total"] is None for r in test for v in r["models"].values()))
        self.assertTrue(all(r["models"]["LEARNED_RAW"]["margin"] is None for r in test))
        self.assertTrue(all(not r["models"] and r["base_p"] is None for r in rows if r["season"] in ("2021","2022")))
