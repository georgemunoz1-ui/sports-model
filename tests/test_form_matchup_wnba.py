from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from research import form_matchup_wnba as w


class WNBAFormTests(unittest.TestCase):
    def test_original_price_orientation_and_provider(self):
        game={"game_id":1,"home_id":2,"away_id":3}
        side=lambda tid,line,juice,ml: {
            "team":{"$ref":"https://host/teams/"+str(tid)},
            "close":{"pointSpread":{"american":str(line)},"spread":{"american":str(juice)},
                     "moneyLine":{"american":str(ml)}}}
        q={"$ref":"https://host/events/1/competitions/1/odds/58",
           "provider":{"id":"58","name":"ESPN BET"},
           "homeTeamOdds":side(2,-2.5,-105,-125),"awayTeamOdds":side(3,2.5,-110,115),
           "close":{"total":{"american":"160.5"},"over":{"american":"-107"},"under":{"american":"-113"}}}
        with TemporaryDirectory() as d:
            file=Path(d)/"1.json"
            file.write_text(json.dumps({"items":[dict(q, provider={"id":"59","name":"ESPN Bet - Live Odds"}),q]}))
            r=list(w.csv.DictReader(w.io.StringIO(w.extract_prices([game],d).decode())))[0]
            self.assertEqual((r["home_ml"],r["away_ml"],r["home_spread"],r["total_line"]),
                             ("-125","115","-2.5","160.5"))
            q["homeTeamOdds"]["team"]["$ref"]="https://host/teams/33"
            file.write_text(json.dumps({"items":[q]}))
            with self.assertRaisesRegex(ValueError,"side conflict"):
                w.extract_prices([game],d)

    def test_price_cache_and_schedule(self):
        from harness import wnba_model_v1 as native
        w._sources()
        quotes=w._quotes()
        index=w._espn_index(native)
        games=[g for g in native.build_games() if g["season"]==2025 and g["H"]["stype"]=="regular-season"]
        self.assertEqual(len(games),286)
        for g in games:
            schedule=index[(g["date"],g["home"],g["away"],g["hpts"],g["apts"])]
            price=quotes[str(schedule["game_id"])]
            self.assertEqual((price["home_id"],price["away_id"]),(str(schedule["home_id"]),str(schedule["away_id"])))
        self.assertEqual(len({g["gid"] for g in games}),len(games))

    def test_same_day_outcomes_cannot_reach_state_or_training(self):
        class State:
            def __init__(self): self.events=[]
            def update(self,g): self.events.append(g["gid"])
        class Native:
            TeamState=State
            BURN_IN=1
            @staticmethod
            def make_rows(games):
                return ([{"date":g["date"],"gid":g["gid"]} for g in games],None,None)
            @staticmethod
            def fit_full(rows): return [r["gid"] for r in rows]
            @staticmethod
            def predict_slate(model,state,lg,slate,year):
                assert state.events == model == ["old"]
                assert lg == (150.,1,40.)
                return [{"p_home":.5,"margin_home":0,"total":150}]
        def fixture(day,gid,h,a):
            box=dict(stype="regular-season",fga=40,oreb=0,tov=0,fta=0)
            return dict(date=day, gid=gid, season=2025,home=h,away=a,hpts=80,apts=70,H=box,A=box)
        source=[fixture("2025-05-10","old","X","Y"),fixture("2025-05-11","a","A","B"),
                fixture("2025-05-11","b","X","Y")]
        index={(g["date"],g["home"],g["away"],80,70):{"game_date_time":datetime(2025,5,11,tzinfo=timezone.utc),
                                                        "game_id":g["gid"]} for g in source}
        result=w._build(Native,source,index,{})
        self.assertEqual([r["base_p"] for r in result],[None,.5,.5])
