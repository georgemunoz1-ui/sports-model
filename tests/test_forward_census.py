"""Offline fixture census tests. Nothing may reach a registration/ledger."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, call

from scripts import pull_forward_census as c

DAY = date(2099, 12, 27)
START = datetime(2099, 12, 28, 1, tzinfo=timezone.utc)  # Still the 27th Eastern
IMAGE = "sha256:" + "a" * 64
MIRROR = "http://127.0.0.1:31337", IMAGE
GAME = dict(gameID="987", startTimeEpoch=str(int(START.timestamp())),
            startDate="12/27/2099", gameState="pre",
            home={"names": {"seo": "team-a"}, "score": ""},
            away={"names": {"seo": "team-b"}, "score": ""})


def page(*games):
    return json.dumps(dict(updated_at="2099-12-26 01:02:03", inputMD5Sum="mock",
                           games=[{"game": game} for game in games])).encode()


class CensusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.object(c, "ROOT", self.root))

    def test_jail(self):
        for p in ("data/training/native/test", self.root / "data/training/native"):
            with self.assertRaisesRegex(ValueError, "PATH_REFUSED_TRAINING_LANE"):
                c.destination(p)
        for p in ("data/forward/other", "/tmp/elsewhere", c.JAIL / "../escape"):
            with self.assertRaisesRegex(ValueError, "PATH_REFUSED"):
                c.destination(p)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_symlink_and_traversal(self):
        (self.root / "data/training/native").mkdir(parents=True)
        (self.root / "data/forward").mkdir()
        (self.root / c.JAIL).symlink_to(self.root / "data/training/native")
        with self.assertRaisesRegex(ValueError, "PATH_REFUSED_TRAINING_LANE"):
            c.destination(c.JAIL / "a")
        with self.assertRaisesRegex(ValueError, "PATH_REFUSED"):
            c.destination("data/forward/../training/native")

    @patch.object(c, "local_mirror", return_value=None)
    @patch.object(c.time, "sleep")
    @patch.object(c, "fetch", return_value=page(GAME))
    def test_demo_sidecar_and_jail(self, fetch, sleep, local):
        rows, meta = c.capture(DAY)
        c.capture(DAY)
        self.assertEqual(sleep.call_args_list, [call(0.4), call(0.4)])
        fetch.assert_called_with(c.DEMO + "/scoreboard/basketball-men/d1/2099/12/27")
        with self.assertRaisesRegex(ValueError, "PATH_REFUSED_TRAINING_LANE"):
            c.save("data/training/native", rows, meta)
        folder = c.save(c.JAIL, rows, meta)
        with self.assertRaises(FileExistsError):
            c.save(c.JAIL, rows, meta)
        raw = (folder / "fixtures.jsonl").read_bytes()
        row = json.loads(raw)
        manifest = json.loads((folder / "manifest.json").read_bytes())
        self.assertEqual(row["provider"], "ncaa-api")
        self.assertEqual(row["provider_game_id"], "987")
        self.assertNotIn("score", str(row))
        self.assertEqual(manifest["source_sha256"], sha256(page(GAME)).hexdigest())
        self.assertEqual(manifest["rows_sha256"], sha256(raw).hexdigest())
        self.assertEqual(manifest["lane"], "FORWARD_FIXTURE_CENSUS")
        self.assertIs(manifest["certified_forward_eligible"], False)
        self.assertEqual(manifest["endpoint"], "public-demo")
        self.assertIsNone(manifest["mirror_version"])
        self.assertEqual(manifest["provider"], "ncaa-api")
        self.assertEqual(datetime.fromisoformat(manifest["retrieved_utc"]).tzinfo, timezone.utc)

    @patch.object(c.time, "sleep")
    @patch.object(c, "fetch", return_value=page(GAME))
    @patch.object(c.subprocess, "run")
    def test_docker_bound_to_inspected_image(self, run, fetch, sleep):
        ports = '[{"HostIp":"127.0.0.1","HostPort":"31337"}]'
        run.return_value.stdout = f"true {IMAGE} henrygd/ncaa-api:latest {ports}"
        _, meta = c.capture(DAY)
        self.assertEqual(meta["mirror_version"], IMAGE)
        self.assertEqual(meta["endpoint"], "local-docker")
        fetch.assert_called_once_with(MIRROR[0] + "/scoreboard/basketball-men/d1/2099/12/27")
        sleep.assert_not_called()
        run.return_value.stdout = f"true {IMAGE} unknown {ports}"
        self.assertIsNone(c.local_mirror("ncaa-api"))

    @patch.object(c.time, "sleep")
    @patch.object(c, "local_mirror", side_effect=[MIRROR, None])
    @patch.object(c, "fetch", side_effect=[page(GAME), page(dict(GAME, gameID="999"))])
    def test_container_change_discards_local_rows(self, fetch, local, sleep):
        rows, meta = c.capture(DAY)
        self.assertEqual(meta["endpoint"], "public-demo")
        self.assertIsNone(meta["mirror_version"])
        self.assertEqual([row["provider_game_id"] for row in rows], ["999"])

    @patch.object(c.time, "sleep")
    @patch.object(c, "local_mirror", return_value=MIRROR)
    @patch.object(c, "fetch", side_effect=[subprocess.TimeoutExpired("curl", 14), page(GAME)])
    def test_timeout_falls_back(self, fetch, local, sleep):
        _, meta = c.capture(DAY)
        self.assertEqual(meta["endpoint"], "public-demo")
        self.assertEqual(fetch.call_count, 2)
        sleep.assert_called_once_with(0.4)

    def test_invalid_or_ambiguous_census(self):
        for raw in [page(), page(GAME, GAME), page(GAME, dict(GAME, gameID="999")),
                    page(dict(GAME, startDate="12/28/2099")), page(dict(GAME, gameState="live")),
                    b'{"games": [],"games": []}']:
            with self.assertRaises(ValueError):
                c.fixtures(raw, DAY, datetime(2099, 12, 26, tzinfo=timezone.utc))
        with self.assertRaisesRegex(ValueError, "NOT_PREGAME"):
            c.fixtures(page(GAME), DAY, START)
