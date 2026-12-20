"""Verify retention and refusal paths, including the same CLI used by Actions."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import research_coverage_readback as coverage
from . import hosted


class HostedTests(unittest.TestCase):
    def test_missing_inputs_do_not_look_like_zero_game_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/"out"
            args = ["coverage","--date","2026-12-20","--run-id","123","--attempt","1",
                    "--producer-sha","a"*40,"--inputs",tmp,"--output",str(dest)]
            with patch("sys.argv",args), patch.object(hosted.empirical,"report",
                    return_value=dict(status="RED/HOLD")), patch("builtins.print"):
                coverage.main()
            receipt = coverage.read(dest/"research-coverage.json")["accuracy_v2"]
            path = dest/receipt["path"]
            self.assertEqual(receipt["sha256"],coverage.digest(path))
            record = coverage.read(path)
            self.assertFalse(record["action_authority"])
            self.assertEqual(record["nfl"]["status"],"HOLD")
            self.assertIsNone(receipt["joint_rows"])
            self.assertEqual(record["selection"]["reason"],"NO_ELIGIBLE_LEDGER")

    def test_gate_never_infers_starter_from_missing_report(self):
        row = dict(qb_name="fixture",qb_linked=True,scheduled_qb_inactive=None,
                   inactive_qb_unresolved=False,scheduled_qb_out=False)
        teams = dict(A=row,B=dict(row))
        event = dict(teams=teams,weekly_verified=True)
        hosted.personnel_gate(event,("A","B"))
        for change in ({"scheduled_qb_out":True},{"scheduled_qb_out":None},
                       {"scheduled_qb_inactive":True},{"inactive_qb_unresolved":True},{"qb_linked":False}):
            with self.assertRaises(ValueError):
                hosted.personnel_gate(dict(event,teams=dict(teams,A=dict(row,**change))),("A","B"))
        with self.assertRaises(ValueError):
            hosted.personnel_gate(dict(event,weekly_verified=False),("A","B"))

    def test_mass_and_sides(self):
        def sides(x,y,a,b):
            return {x:dict(win=.6,push=0,loss=.4,line=a),y:dict(win=.4,push=0,loss=.6,line=b)}
        data = dict(moneyline=sides("HOME","AWAY",None,None),margin=sides("HOME","AWAY",3,-3),
                    total=sides("OVER","UNDER",41.5,41.5))
        hosted.verify_markets(data)
        data["margin"]["HOME"]["win"] = .7
        data["margin"]["HOME"]["loss"] = .3
        with self.assertRaisesRegex(ValueError,"OPPOSITES"):
            hosted.verify_markets(data)
