"""Catalog verification uses disposable copies. No vendor code is imported."""
import shutil
import tempfile
import unittest
from collections import Counter
from pathlib import Path

if __package__:
    from . import skill_catalog as catalog
else:
    import skill_catalog as catalog


class CatalogTest(unittest.TestCase):
    def test_all_references(self):
        index = catalog.build()
        rows = index["skills"]
        self.assertEqual(Counter(r["source"] for r in rows.values()),
                         {"mattpocock": 39, "cursor": 60, "addyosmani": 26})
        self.assertEqual(sum(r["manual_only"] for r in rows.values()), 83)
        self.assertEqual(sum(r["in_progress"] for r in rows.values()), 9)
        self.assertEqual(set(rows), {n for route in index["routes"].values() for n in route})
        for name in ("teach", "tdd"):
            self.assertEqual(rows[name]["source"], "mattpocock")
            self.assertEqual(rows["pstack-" + name]["source"], "cursor")

    def test_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            shutil.copytree(catalog.ROOT/".agents", base/".agents")
            shutil.copy(catalog.ROOT/"skills-lock.json", base)
            file = base/".agents/skills/tdd/SKILL.md"
            raw = file.read_bytes()
            file.write_bytes(raw + b" ")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                catalog.build(base)
            file.unlink()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                catalog.build(base)
            file.symlink_to(catalog.ROOT/".agents/skills/tdd/SKILL.md")
            with self.assertRaisesRegex(ValueError, "linked"):
                catalog.build(base)
            file.unlink()
            file.write_bytes(raw)
            (file.parent/"unexpected").touch()
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                catalog.build(base)
