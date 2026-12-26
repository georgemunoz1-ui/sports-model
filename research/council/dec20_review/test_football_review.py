import unittest
from football_review import MODELS, QB, review_nfl_contracts, overtime_support
def pair(a,b):
    return {a:(1,{b:1})}
class Overtime(unittest.TestCase):
    def call(self,*phases,**kw):
        return overtime_support(20,phases,input_phase="REGULATION",**kw)
    def test_two_ot(self):
        self.assertEqual(self.call(pair(7,7),pair(6,8),pair(0,2)),({(33,35):1},0))
    def test_ot1_stop(self):
        self.assertEqual(self.call(pair(3,0),pair(6,8),pair(0,2)),({(23,20):1},0))
    def test_ot2_forbid_kick(self):
        with self.assertRaises(ValueError):self.call(pair(7,7),pair(7,7),pair(0,2))
    def test_ot3_only_two(self):
        with self.assertRaises(ValueError):self.call(pair(7,7),pair(8,8),pair(0,3))
    def test_repeat_and_tail(self):
        finals,tail=self.call(pair(7,7),pair(8,8),{2:(1,{2:.5,0:.5})},limit=4)
        self.assertEqual(finals,{(37,35):.5,(39,37):.25})
        self.assertEqual(tail,.25)
    def test_unresolved(self):
        self.assertEqual(self.call(pair(0,0),pair(0,0),pair(0,0)),({},1))
    def test_no_double_count(self):
        with self.assertRaises(ValueError):overtime_support(20,[],input_phase="FINAL")
    def test_bad_mass(self):
        with self.assertRaises(ValueError):self.call(pair(7,7),pair(6,8),{2:(1,{2:.5,0:.7})})
class NFL(unittest.TestCase):
    def setUp(self):
        self.ev=dict(home_team="H",away_team="A",event_id="x",start_time_utc="2026-12-20T18:00:00Z")
        self.rows=[dict(**self.ev, league="NFL", product=p, action_authority=False,official_units=0,
             input_cutoff_utc="2026-12-20T17:00:00Z",issued_utc="2026-12-20T17:01:00Z",
             model_parent=dict(model_id=m,run_id="r",receipt=dict(selected_run_id="r"),provenance=dict(parent_model_id=QB)),
             source=dict(procedure=m)) for p,m in MODELS.items()]
    def check(self):
        return review_nfl_contracts(self.rows,self.ev,lambda _:None)
    def test_valid_mock(self):self.assertEqual(self.check(),"STRUCTURE_ONLY")
    def test_missing(self):
        self.rows.pop()
        with self.assertRaises(ValueError):self.check()
    def test_wrong_model(self):
        self.rows[1]["model_parent"]["model_id"]=QB
        self.rows[1]["source"]["procedure"]=QB
        with self.assertRaises(ValueError):self.check()
    def test_identity(self):
        self.rows[1]["away_team"]="X"
        with self.assertRaises(ValueError):self.check()
    def test_late(self):
        self.rows[2]["issued_utc"]=self.ev["start_time_utc"]
        with self.assertRaises(ValueError):self.check()
    def test_bad_total(self):
        self.rows[2]["model_parent"]["receipt"]["selected_run_id"]="stale"
        with self.assertRaises(ValueError):self.check()
