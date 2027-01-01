"""Offline contracts for local official NBA training capture. No live NBA requests."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts import capture_nba_training as nba
from scripts.training_boundary import verify_training_receipt


GID, HOME, AWAY = "0022000180", 1610612738, 1610612753
TIP = "2021-01-16T00:30:00Z"


def sources():
    # Tiny provider doubles. Both possession counts come from the advanced box.
    live = dict(gameId=GID, gameTimeUTC=TIP, gameStatus=3, period=4, regulationPeriods=4,
                homeTeam=dict(teamId=HOME, score=99), awayTeam=dict(teamId=AWAY, score=94))
    advanced = dict(gameId=GID, homeTeamId=HOME, awayTeamId=AWAY,
                    homeTeam=dict(teamId=HOME, statistics=dict(possessions=92.)),
                    awayTeam=dict(teamId=AWAY, statistics=dict(possessions=93.)))
    actions = []
    for period in range(1, 5):
        for owner in [HOME, AWAY]:
            actions.append(dict(actionNumber=len(actions)+1, period=period, actionType="2pt",
                                teamId=owner, possession=owner, scoreHome="0", scoreAway="0"))
        actions.append(dict(actionNumber=len(actions)+1, period=period, actionType="period",
                            subType="end", scoreHome="99" if period==4 else "0",
                            scoreAway="94" if period==4 else "0"))
    return dict(BoxScore=dict(meta=dict(code=200), game=live),
                PlayByPlay=dict(meta=dict(code=200), game=dict(gameId=GID, actions=actions)),
                BoxScoreAdvancedV3=dict(meta=dict(code=200), boxScoreAdvanced=advanced))


class Training(unittest.TestCase):
    def setUp(self):
        self.game = nba.fixture(GID, HOME, AWAY, TIP)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        root = patch.object(nba, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)

    def test_training_only_exclusive_and_ordered(self):
        docs = sources()
        with patch.object(nba, "request", side_effect=lambda kind, gid, timeout: docs[kind]) as call:
            path = nba.capture(self.game)
            self.assertEqual(path, self.root/"data"/"training"/"nba"/(GID+".json"))
            with self.assertRaises(FileExistsError):
                nba.capture(self.game)
            self.assertEqual(call.call_count, 3)
        receipt = json.loads(path.read_bytes())
        self.assertEqual(receipt["lane"], "TRAINING_ONLY")
        p = verify_training_receipt(receipt)
        self.assertFalse(p["historical_availability_proven"] or p["forward_eligible"] or p["action_authority"])
        self.assertEqual(p["fitter_row"], dict(event_id="NBA:"+GID, game_utc=self.game["game_utc"],
                         home_team=str(HOME), away_team=str(AWAY), home_pts=99, away_pts=94, possessions=92.5))
        self.assertEqual(p["sources"]["PlayByPlay"]["response"], docs["PlayByPlay"])
        receipt["payload"]["home_possessions"] += 1
        with self.assertRaises(ValueError):
            verify_training_receipt(receipt)

    def test_optional_terminal_game_marker(self):
        d = sources()
        acts = d["PlayByPlay"]["game"]["actions"]
        acts.append(dict(actionType="game", subType="end", period=4,
                         actionNumber=13, scoreHome="99", scoreAway="94"))
        self.assertEqual(nba.normalize(self.game, d)["action_count"], 13)
        acts[-2]["scoreHome"] = "98"
        with self.assertRaises(ValueError):
            nba.normalize(self.game, d)

    def test_real_request_wiring_with_stubs(self):
        for kind, module in (("BoxScore", "nba_api.live.nba.endpoints.boxscore"),
                             ("PlayByPlay", "nba_api.live.nba.endpoints.playbyplay"),
                             ("BoxScoreAdvancedV3", "nba_api.stats.endpoints.boxscoreadvancedv3")):
            cls = Mock()
            with patch.dict(sys.modules, {module: SimpleNamespace(**{kind: cls})}):
                self.assertIs(nba._provider(kind, GID, 7), cls.return_value)
            params = cls.call_args.kwargs
            self.assertEqual((params["game_id"], params["timeout"]), (GID, 7))
            if kind == "BoxScoreAdvancedV3":
                self.assertEqual([params[k] for k in ("start_period","end_period","start_range",
                                                      "end_range","range_type")], [0]*5)

    def test_cli_classifies_timeout_and_refuses_hosted_run(self):
        import io
        args = ["--game-id", GID, "--home-team-id", str(HOME),
                "--away-team-id", str(AWAY), "--game-utc", TIP]
        for hosted, expected in [("true", "MODEL_NOT_APPROVED"), ("false", "PIPELINE_FAILURE REQUEST_TIMEOUT")]:
            with patch.dict(nba.os.environ, GITHUB_ACTIONS=hosted), patch("sys.stderr", new_callable=io.StringIO) as log, \
                    patch.object(nba, "request", side_effect=TimeoutError) as call:
                with self.assertRaises(SystemExit) as stop:
                    nba.main(args)
                self.assertEqual(stop.exception.code, 2)
                self.assertIn(expected, log.getvalue())
                self.assertEqual(call.call_count, int(hosted == "false"))

    def test_bad_timeout_and_transport_error(self):
        for value in (0, 121, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                nba.bounded([sys.executable, "-c", "print(1)"], value)
        with self.assertRaises(RuntimeError):
            nba.bounded([sys.executable, "-c", "raise SystemExit(1)"], 3.)

    def test_wrong_id_time_team_and_season(self):
        for args in [("401901149", HOME, AWAY, TIP), ("0042000180", HOME, AWAY, TIP),
                     (GID, 8, 16, TIP), (GID, HOME, HOME, TIP), (GID, HOME, AWAY, TIP[:-1]),
                     (GID, HOME, AWAY, "2022-01-16T00:30:00Z")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                nba.fixture(*args)

    def test_capture_rejects_wrong_source_details(self):
        for source, path, value in [
                ("BoxScore", ("game", "gameStatus"), 2),
                ("BoxScore", ("game", "gameId"), "0022000181"),
                ("BoxScore", ("game", "gameTimeUTC"), "2021-01-16T00:31:00Z"),
                ("PlayByPlay", ("game", "actions", -1, "scoreHome"), "98"),
                ("PlayByPlay", ("game", "gameId"), "0022000181"),
                ("PlayByPlay", ("game", "actions", 1, "teamId"), 1610612739),
                ("PlayByPlay", ("game", "actions", 0, "possession"), 1610612739),
                ("PlayByPlay", ("game", "actions", 1, "actionNumber"), 1),
                ("PlayByPlay", ("game", "actions", 2, "subType"), "start"),
                ("PlayByPlay", ("game", "actions"), []),
                ("BoxScoreAdvancedV3", ("boxScoreAdvanced", "homeTeamId"), AWAY),
                ("BoxScoreAdvancedV3", ("boxScoreAdvanced", "gameId"), "0022000181"),
                ("BoxScoreAdvancedV3", ("meta", "code"), 503)]:
            docs = sources()
            obj = docs[source]
            for key in path[:-1]:
                obj = obj[key]
            obj[path[-1]] = value
            with self.subTest(path=path), patch.object(nba,"request",side_effect=lambda k,*a: docs[k]), self.assertRaises(ValueError):
                nba.capture(self.game)
            self.assertFalse((self.root/"data").exists())

    def test_no_estimated_possession_fallback(self):
        for bad in (0, -7, float("nan"), float("inf"), "92", True, None):
            docs = sources()
            stats = docs["BoxScoreAdvancedV3"]["boxScoreAdvanced"]["awayTeam"]["statistics"]
            stats.update(possessions=bad, estimatedPace=94)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                nba.normalize(self.game, docs)

    def test_timeout_and_partial_capture(self):
        with patch.object(nba,"request",side_effect=[sources()["BoxScore"], TimeoutError("simulated")]):
            with self.assertRaises(TimeoutError):
                nba.capture(self.game)
        self.assertFalse((self.root/"data").exists())

    def test_wall_deadline_includes_trickling_output(self):
        code = "import time\nfor i in range(200):print('x', flush=True);time.sleep(.05)"
        t = time.monotonic()
        with self.assertRaises(TimeoutError):
            nba.bounded([sys.executable, "-c", code], .3)
        self.assertLess(time.monotonic()-t, 3)

    def test_redirected_destination_rejected(self):
        (self.root/"other").mkdir()
        try:
            (self.root/"data").symlink_to(self.root/"other",target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        with patch.object(nba,"request") as req, self.assertRaises(ValueError):
            nba.capture(self.game)
        req.assert_not_called()


if __name__ == "__main__":
    unittest.main()
