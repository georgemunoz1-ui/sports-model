"""Offline pregame source and tamper controls."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from scripts import nfl_starter_capture as s
from scripts import nfl_personnel_evidence as e

DAY, KEY = "2026-12-20", "2026_15_JAX_HOU"
NOW, KICK = DAY+"T17:00Z", DAY+"T18:00Z"


class StarterCapture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = dict(game_id=KEY, gameday=DAY, gametime="13:00", week="15", season="2026",
                         home_team="HOU", away_team="JAX", game_type="REG")
        self.report = dict(date=DAY, season=2026, week=15, started_at_utc=DAY+"T16:58Z",
                           finished_at_utc=NOW, scheduled_fixtures=[dict(event_id=KEY,
                           start_time_utc=KICK, away_team="JAX", home_team="HOU")])
        url = e.inactive_url(2026,15)
        raw = (f'<link rel="canonical" href="{url}"><time dateTime="{DAY}T16:30Z"></time>'
               '<h3>JAGUARS</h3><ul><li>QB Old Player</li></ul>'
               '<h3>TEXANS</h3><ul><li>LB Other Player</li></ul>').encode()
        self.event = dict(teams={team:dict(inactive_players=e.inactive_players(raw,team))
                                 for team in ("JAX","HOU")})
        self.csv = ("season,week,game_type,team,position,full_name,gsis_id,status\n"
                    "2026,15,REG,JAX,QB,New Player,00-0000001,ACT\n"
                    "2026,15,REG,JAX,QB,Old Player,00-0000002,ACT\n"
                    "2026,15,REG,HOU,QB,Starter Name,00-0000003,ACT\n"
                    "2026,15,REG,HOU,LB,Other Player,00-0000004,ACT\n")
        self.title = "QB New Player will start against the Texans"
        self.time = DAY+"T16:00Z"
        self.raw = raw

    def fake(self, req, timeout):
        url = req.full_url
        if url == e.inactive_url(2026,15):
            data = self.raw
        elif url == s._weekly(2026):
            data = self.csv.encode()
        elif url.endswith("/news/"):
            data = b'<a href="/news/qb-will-start-today"></a>'
        else:
            title = self.title if 'jaguars.com' in url else "Starter Name is the starter vs Jaguars"
            data = (f'<link rel="canonical" href="{url}"><time datetime="{self.time}"></time>'
                    f'<h1>{title}</h1>').encode()
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.geturl.return_value = url
        response.read.return_value = data
        return response

    def capture(self):
        with patch.object(s.daily,"now",return_value=s.daily.instant(NOW)), \
                patch.object(s,"urlopen",side_effect=self.fake), patch.object(e,"urlopen",side_effect=self.fake):
            self.report["inactive_source"] = e.capture_inactives(DAY,2026,15,self.root)
            self.report["starter_sources"] = s.capture_starter_sources(self.report,self.root)

    def load(self, cutoff=NOW):
        return s.load_starters(self.game,self.event,self.root,self.report,cutoff)

    def test_positive_replacement_and_tamper(self):
        self.capture()
        result = self.load()
        self.assertEqual(result["status"], "VERIFIED", result)
        self.assertFalse(result["active_roster_complete"])
        self.assertFalse(result["action_authority"])
        self.assertEqual(result["teams"]["JAX"]["active_ids"], ["00-0000001"])
        self.assertEqual(result["teams"]["JAX"]["inactive_ids"], ["00-0000002"])
        self.assertEqual(self.load(KICK)["status"],"HOLD")
        self.assertEqual(self.load(DAY+"T16:59Z")["status"],"HOLD")
        ref = self.report["starter_sources"]["games"][KEY]["JAX"]["article"]
        (self.root/ref["source"]["path"]).write_bytes(b"changed")
        self.assertEqual(self.load()["status"],"HOLD")

    def test_no_inference_from_absence_or_depth(self):
        for title in ("QB New Player may start against Texans", "New Player will not start against Texans",
                      "New Player will start vs Panthers", "Old Player will start vs Texans",
                      "New Player will start vs Texans?", "New Player is QB1"):
            with self.subTest(title=title):
                self.title = title
                self.capture()
                result = self.load()
                self.assertEqual(result["status"], "HOLD")
                self.assertFalse(result["teams"])

    def test_wrong_week_stale_identity_and_changed_inactives(self):
        self.capture()
        self.event["teams"]["HOU"]["inactive_players"] = []
        self.assertEqual(self.load()["status"], "HOLD")
        self.event["teams"]["HOU"]["inactive_players"] = e.inactive_players(self.raw,"HOU")
        self.time = "2026-12-19T17:59Z"
        self.capture()
        self.assertEqual(self.load()["status"],"HOLD")
        self.time = NOW
        self.csv = self.csv.replace("2026,15","2026,14")
        self.capture()
        self.assertEqual(self.load()["status"],"HOLD")

    def test_missing_inactive_source_makes_no_requests(self):
        with patch.object(s,"urlopen") as call:
            self.assertEqual(s.capture_starter_sources(self.report,self.root)["status"],"HOLD")
            call.assert_not_called()

    def test_sources_to_shadow(self):
        import json
        from research.accuracy_v2 import personnel_stage as stage
        from research.accuracy_v2 import test_personnel_inference as fixture
        from scripts import daily_nfl_recovery as pins
        self.capture()
        f = fixture.ConfirmedPersonnel()
        f.setUp()
        self.game.update(away_qb_id=fixture.QB2, away_qb_name="Old Player",
                         home_qb_id=fixture.QB3, home_qb_name="Starter Name")
        qbs = {"JAX":dict(id=fixture.QB2),"HOU":dict(id=fixture.QB3)}
        f.context["personnel"]["state"] = dict(quarterbacks=qbs)
        f.context["personnel"].update(available_by_utc=NOW,retrieved_at_utc=NOW)
        packet = dict(base=f.base, context=f.context)
        package = dict(event_inputs={KEY:packet}, captured_at_utc=NOW, source_fetches=[])
        url = "https://www.nfl.com/news/nfl-week-15-injury-report-2026-season"
        raw = (f'<link rel="canonical" href="{url}"><time dateTime="{DAY}T16:30Z"></time>'
               '<h3>JAGUARS</h3><ul><li>OUT: QB Old Player (ankle)</li></ul>'
               '<h3>TEXANS</h3><ul><li>QUESTIONABLE: LB Other Player (knee)</li></ul>').encode()
        directory = self.root/"weekly"
        src = s.retain(directory,raw)
        rec = s.retain(directory,json.dumps(dict(status=200,url=url,sha256=src["sha256"],
                                                start_utc=NOW,fetched_utc=NOW)).encode())
        s.daily.write(directory/"manifest.json",dict(source=src,receipt=rec))
        self.report.update(status="CAPTURED_SOURCE_ONLY",source_sha256=src["sha256"],
                           receipt_sha256=rec["sha256"],descriptor_sha256=s.daily.digest(directory/"manifest.json"))
        articles = {}
        for kind in ("weekly","inactive"):
            blob, meta = e._article(self.root,self.report,kind,DAY,NOW)
            articles[kind] = blob, dict(meta,season=2026,week=15)
        evidence = dict(schedule_sha256="e"*64,state_id="d"*64,seed_id=pins.SEED_ID)
        prepared = (package,{KEY:f.event},{KEY:self.game},self.root,self.report,articles,evidence)
        d = dict(event=f.event,cutoff_utc=NOW,assimilation=dict(schedule_sha256="e"*64),
                 audit=dict(recovered_model=dict(context_admission=dict(personnel=f.context["personnel"]))))
        row = dict(f.event,diagnostics=d,model_state_config_hash=fixture.digest(f.fit),
                   forecast_status="FORECAST_GENERATED")
        state = dict(qb_state=dict(qb_ratings={fixture.QB1:dict(sum=30,n=200)},
                                   last_qb={"JAX":fixture.QB2,"HOU":fixture.QB3}))
        with patch.object(s.daily,"now",return_value=s.daily.instant(NOW)), \
             patch.object(pins,"MODEL_SHA256",fixture.digest(f.fit)), \
             patch("models.nfl.contextual.weekly_state.for_event",return_value=state), \
             patch("models.nfl.contextual.weekly_state.require_features",return_value={}):
            out = stage._one(row,prepared,NOW,self.root/"stage",dict(model=f.fit,params=f.recovered))
        result = out["result"]
        self.assertTrue(result["starter_changes"]["JAX"]["replacement"])
        self.assertEqual(result["starter_changes"]["HOU"]["injured_inactives"][0]["player_id"],fixture.WR)
        self.assertFalse(result["action_authority"])
        self.assertEqual(packet["context"]["personnel"]["state"],dict(quarterbacks=qbs))

    def test_identical_concurrent_sources(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        ready = threading.Barrier(8)
        raw = b"same index" * 100000
        def write(_):
            ready.wait(timeout=10)
            return s._publish(self.root, raw)
        with ThreadPoolExecutor(max_workers=8) as pool:
            refs = list(pool.map(write, range(8)))
        self.assertTrue(all(r == refs[0] for r in refs))
        self.assertEqual(s.bound_file(self.root, refs[0]), raw)
        (self.root/refs[0]["path"]).write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "RETAINED_SOURCE_CONFLICT"):
            s._publish(self.root, raw)
