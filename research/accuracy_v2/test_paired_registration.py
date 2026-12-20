"""Exercise the real capture parser, writer and reread in a disposable directory."""
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import paired_registration as writer, candidate, paired_feed
from .test_paired_feed import simulated_feed, OBS,GOT,NOW,END


def plan(track, product):
    line = {"moneyline":None,"margin":-3.5,"total":42.5}[product]
    return dict(league=track,event_id="synthetic-"+track,model_id="fixture."+track+".v1",
                model_version="v1",forecast_sha256="a"*64,provider_event_id="fake-"+track,
                home="H",away="A",event_start="2026-12-21T19:30:00Z",product=product,
                side="OVER" if product=="total" else "HOME",line=line,
                settlement="DRAW_NO_BET" if track=="MLS" and product=="moneyline" else "FULL_GAME_OT",
                frozen_at="2026-12-21T17:58:00Z",cutoff="2026-12-21T18:01:00Z",source_id="fixture",
                day="2026-12-21",run="1",attempt="1",sha="c"*40)


def bind(p):
    return sha256(candidate.encode(p)).hexdigest()


class RegistrationTests(unittest.TestCase):
    def test_full_transport_matrix(self):
        proof = []
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            stack.enter_context(patch.object(writer,"_now",return_value=NOW))
            stack.enter_context(patch.object(writer,"_native",return_value=dict(win=.54,loss=.46,push=0)))
            for track in writer.TRACKS:
                for product in paired_feed.MARKETS:
                    p = plan(track,product)
                    stack.enter_context(simulated_feed(root,p,OBS,GOT,END))
                    digest = writer.register(root,None,p,bind(p))
                    self.assertEqual(writer.register(root,None,p,bind(p)),digest)
                    folder = root/writer.DIRECTORY/writer.key(p)
                    record,_ = writer.replay(root,folder,digest)
                    link = record["research_selection"]
                    self.assertEqual(link["disposition"],"QUAL_CANDIDATE")
                    self.assertEqual(link["official_units"],0)
                    self.assertFalse(link["action_authority"])
                    proof.append(dict(track=track,product=product,receipt_sha256=digest,
                                      decision_id=link["decision_id"]))
            report = writer.inventory(root)
            self.assertEqual((report["registered"],report["candidates"]),(27,27))
            self.assertEqual(len(set(r["decision_id"] for r in proof)),27)
            self.assertFalse(report["qualification_authority"])
            from .forward_qualification import report as forward
            for name in ("ledger.jsonl","selection_ledger.jsonl","market_products/grades.jsonl"):
                (root/name).parent.mkdir(exist_ok=True,parents=True)
                (root/name).touch()
            (root/"nfl_products/grades").mkdir(parents=True)
            status = forward(root)
            self.assertEqual(status["errors"],[])
            self.assertEqual(status["unpaired_inventory"]["paired_candidates_pending_certified_grade"],27)
            self.assertEqual(status["eligible_including_training"],0)
            (folder/candidate.LEDGER).write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError,"DECISION_BINDING"):
                writer.inventory(root)
        if os.getenv("GITHUB_ACTIONS")=="true":
            path = Path(os.environ["RUNNER_TEMP"])/"dec21-evidence"
            path.mkdir(exist_ok=True)
            (path/"synthetic-registration.json").write_bytes(candidate.encode(dict(
                evidence="SYNTHETIC_ONLY", simulated=["native mass","operator response","clock"],
                commit=os.environ["GITHUB_SHA"],synthetic_rows=proof,official_units=0,
                eligible_for_qualification=False,production_writes=0)))

    def test_window_and_native_hold(self):
        p = plan("NFL","moneyline")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(writer,"_now",return_value="2026-12-21T07:59:59Z"):
                with self.assertRaisesRegex(ValueError,"BEFORE_COHORT"):
                    writer.register(root,None,p,bind(p))
            self.assertEqual(list(root.iterdir()),[])
            with simulated_feed(root,p,OBS,GOT,END),patch.object(writer,"_now",return_value=NOW), \
                    patch.object(writer,"_native",side_effect=ValueError("PARENT_HELD")):
                with self.assertRaisesRegex(ValueError,"PARENT_HELD"):
                    writer.register(root,None,p,bind(p))
            self.assertEqual(writer.inventory(root)["registered"],0)

    def test_expiry_during_commit(self):
        p = plan("CBB","total")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with simulated_feed(root,p,OBS,GOT,END),patch.object(writer,"_now",side_effect=[NOW,NOW,NOW,END]), \
                    patch.object(writer,"_native",return_value=dict(win=.55,loss=.45,push=0)):
                with self.assertRaisesRegex(ValueError,"OFFER_CLOCK"):
                    writer.register(root,None,p,bind(p))
            self.assertEqual(writer.inventory(root)["registered"],0)

    def test_daily_no_implicit_calls(self):
        from . import paired_daily
        with patch.object(paired_feed,"_request") as request,TemporaryDirectory() as tmp:
            context = {"date":"2026-12-21"}
            with patch.object(paired_daily,"AUTHORIZED",()):
                self.assertEqual(paired_daily.run(Path(tmp),None,context,"shared")["status"],
                                 "NO_AUTHORIZED_PLANS")
                request.assert_not_called()
            p = plan("CBB","moneyline")
            with patch.object(paired_daily,"AUTHORIZED",({"date":context["date"],"contract":p},)), \
                    patch.object(paired_daily,"_bind",return_value=p),simulated_feed(Path(tmp),p,OBS,GOT,END), \
                    patch.object(writer,"_native",return_value=dict(win=.54,loss=.46,push=0)), \
                    patch.object(writer,"_now",return_value=NOW):
                self.assertFalse(paired_daily.run(Path(tmp),None,context,"shared")["rows"])
                out = paired_daily.run(Path(tmp),None,context,"cbb")
                self.assertEqual(out["status"],"PENDING_REMOTE_READBACK")
                self.assertTrue(out["rows"][0]["candidate"])
