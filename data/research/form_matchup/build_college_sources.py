"""Rebuild compressed source tables from the named, hash-pinned archive members.
Run from repository root with PYTHONPATH=. and pyarrow installed.
Usage: python data/research/form_matchup/build_college_sources.py SOURCE_DIRECTORY
This is extraction of existing forecasts, never inference.
"""
import csv
from collections import defaultdict
from datetime import datetime, timedelta
import gzip
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import pyarrow.parquet as pq

from pipelines.cards.close_benchmark_source import CFB_MODELS
from research.cbb_total_attribution import D1

HERE = Path(__file__).resolve().parent
WEST = ZoneInfo("America/Los_Angeles")
CBB = "cbb.men.d1.opponent_adjusted_score_residual.v1.research"
CFB = "cfb.fbs.elo_form_logit_ridge.v1_0.shadow"


def timestamp(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def game(eid, season, start, home, away, hs, vs):
    if int(hs) != float(hs) or int(vs) != float(vs) or home == away:
        raise ValueError(f"Ambiguous sides or scores for {eid}")
    return dict(event_id=eid, season=season, start=timestamp(start).isoformat(),
                home=str(home), away=str(away), home_score=int(hs), away_score=int(vs))


def cbb(files):
    controls = {}
    with files["cbb_oof.csv"].open(newline="") as f:
        for r in csv.DictReader(f):
            controls[r["id"]] = dict(day=r["day"], mh=int(r["actual_margin"]), th=int(r["actual_total"]),
                                     base_p=float(r["p_home"]), base_margin=float(r["margin"]), base_total=float(r["total"]))
    verified = json.loads(files["cbb_verified_finals.json"].read_bytes())["events"]
    finals = {r["event_id"]: r for r in verified}
    for date in ("nov23","dec03","dec04"):
        card = json.loads(files[f"{date}-card.json"].read_bytes())
        board = json.loads(files[f"{date}-scoreboard.json"].read_bytes())
        events = {g["id"]:g for g in board["events"]}
        if card["market_input"] or card["model"]["model_id"] != CBB:
            raise ValueError("CBB native card identity")
        for r in card["forecasts"]:
            eid = r["event_id"].split(":")[1]
            if "model_id" not in r or eid not in finals:
                continue
            s = r["model_input_snapshot"]
            final = finals[eid]
            sides = {t["side"]:t for t in final["teams"]}
            if r["model_id"] != CBB or str(sides["home"]["team_id"]) != s["h"] or str(sides["away"]["team_id"]) != s["a"]:
                raise ValueError("CBB final identity")
            tip = timestamp(r["start_time_utc"])
            if tip != timestamp(final["start_time_utc"]):
                raise ValueError("CBB final start disagreement")
            h,a = (sides[k]["score"] for k in ("home","away"))
            ctl = dict(day=tip.astimezone(WEST).date().isoformat(), home=s["h"],away=s["a"], mh=h-a,th=h+a,
                       base_p=r["p_home_win"],base_margin=r["home_margin"],base_total=r["total"])
            evt = events.get(eid)
            if evt:
                comp = evt["competitions"][0]
                teams = {t["homeAway"]:t["id"] for t in comp["competitors"]}
                dk = [q for q in comp.get("odds",[]) if q["provider"]["id"]=="100"]
                if len(dk)>1 or timestamp(comp["date"])!=tip or teams!={"home":s["h"],"away":s["a"]}:
                    raise ValueError("CBB odds identity")
                if dk:
                    for key,first,second,f1,f2 in (
                        ("moneyline","home","away","home_ml","away_ml"),
                        ("pointSpread","home","away","home_spread_odds","away_spread_odds"),
                        ("total","over","under","over_odds","under_odds")):
                        pair = dk[0].get(key,{})
                        a1,a2 = [pair.get(side,{}).get("close",{}) for side in (first,second)]
                        if not (a1.get("odds") and a2.get("odds")):continue
                        def price(v):
                            return 100 if v=="EVEN" else int(v)
                        try:
                            prices = (price(a1["odds"]), price(a2["odds"]))
                        except (ValueError, TypeError):
                            continue
                        if any(abs(p)<100 for p in prices):
                            continue
                        if key!="moneyline":
                            if not a1.get("line") or not a2.get("line"):continue
                            l1,l2 = [float(str(v["line"]).lstrip("ouOU")) for v in (a1,a2)]
                            if l1 != (l2 if key=="total" else -l2):continue
                            ctl["total_line" if key=="total" else "home_spread"] = l1
                        ctl[f1],ctl[f2] = prices
            if eid in controls: raise ValueError("Duplicate native CBB control")
            controls[eid] = ctl
    games = []
    for year in (2025,2026,2027):
        schedule = pq.read_table(files[f"mbb_schedule_{year}.parquet"]).to_pylist()
        boxes = defaultdict(list)
        keys = ["field_goals_attempted","offensive_rebounds","total_turnovers","free_throws_attempted"]
        for b in pq.read_table(files[f"mbb_box_{year}.parquet"],columns=["game_id","team_id","team_score"]+keys).to_pylist():
            boxes[str(b["game_id"])].append(b)
        for s in schedule:
            if not (s["status_type_name"]=="STATUS_FINAL" and s["status_type_completed"] and
                    s["home_conference_id"] in D1 and s["away_conference_id"] in D1):continue
            day = timestamp(s["date"]).astimezone(WEST).date().isoformat()
            if day>"2026-12-04":continue
            eid = str(s["game_id"])
            g = game("CBB:"+eid,f"{year-1}-{year%100:02}",s["date"],s["home_id"],s["away_id"],s["home_score"],s["away_score"])
            bs = boxes[eid]
            source_sides = {(int(g[side]),g[side+"_score"]) for side in ("home","away")}
            valid = len(bs)==2 and {(b["team_id"],b["team_score"]) for b in bs}==source_sides
            pos = None
            if valid and all(b[k] is not None and isfinite(b[k]) and b[k]>=0 for b in bs for k in keys):
                pos = sum(b[keys[0]]-b[keys[1]]+b[keys[2]]+0.475*b[keys[3]] for b in bs)/2
            g["possessions"] = pos if pos and pos>0 else None
            ctl = controls.pop(eid,None)
            if ctl:
                hs,vs=g["home_score"],g["away_score"]
                if (day,hs-vs,hs+vs)!=(ctl["day"],ctl["mh"],ctl["th"]):raise ValueError("CBB OOF score/date disagreement "+eid)
                if "home" in ctl and (g["home"],g["away"])!=(ctl["home"],ctl["away"]):raise ValueError("CBB control sides")
                g.update({k:v for k,v in ctl.items() if k not in ("day","mh","th","home","away")})
            games.append(g)
    if controls:raise ValueError(f"CBB unjoined controls {list(controls)[:4]}")
    return games


def cfb(files):
    schedule = json.loads(files["cfb-bound.json"].read_bytes())["games"]
    games, native, first_kick = {}, {}, {}
    for r in schedule:
        if r["home_division"] == r["away_division"] == "fbs":
            week_key = (r["season"], r["week"])
            kick = timestamp(r["start_time_utc"])
            first_kick[week_key] = min(first_kick.get(week_key, kick), kick)

    def history_boundary(start, year, week):
        kick = timestamp(start)
        block = min(kick, first_kick.get((year, week), kick))
        return (block - timedelta(hours=24, microseconds=1)).isoformat()

    for r in schedule:
        if not (r["season"]>=2021 and r["season_type"]=="regular" and r["completed"] and
                {r["home_division"],r["away_division"]}.intersection(("fbs","fcs"))):continue
        eid=r["event_id"]
        g=game(eid,str(r["season"]),r["start_time_utc"],r["home_id"],r["away_id"],r["home_points"],r["away_points"])
        g.update(models={},scope=f"{r['home_division']}/{r['away_division']}", history_before_utc=history_boundary(g["start"],r["season"],r["week"]))
        if eid in games:raise ValueError("Duplicate college schedule")
        games[eid],native[eid]=g,r
    for week in range(1,8):
        for e in json.loads(files[f"fcs-week-{week}.json"].read_bytes())["events"]:
            if e["season"]["year"]!=2026 or e["season"]["type"]!=2 or e["week"]["number"]!=week:raise ValueError("FCS schedule slice")
            if not e["status"]["type"]["completed"]:continue
            co=e["competitions"][0]
            sides={s["homeAway"]:s for s in co["competitors"]}
            h,a=sides["home"],sides["away"]
            eid="CFB:"+e["id"]
            row=game(eid,"2026",co["date"],h["id"],a["id"],h["score"],a["score"])
            if eid in games:
                if any(games[eid][k]!=row[k] for k in ("home","away","home_score","away_score")):
                    raise ValueError("FCS cross-source game disagreement "+eid)
                continue
            row.update(models={},scope="ESPN_FCS_GROUP_SUPPLEMENT", history_before_utc=history_boundary(row["start"],2026,week))
            games[eid]=row
    for r in pq.read_table(files["cfb_v1_oof.parquet"]).to_pylist():
        eid="CFB:"+str(r["game_id"])
        if eid not in native:continue
        g=games[eid]
        n=native[eid]
        if (r["home_team"],r["away_team"],str(r["season"]),r["margin"],r["y"])!=(n["home_team"],n["away_team"],g["season"],g["home_score"]-g["away_score"],int(g["home_score"]>g["away_score"])):
            raise ValueError("CFB original OOF identity "+eid)
        g["models"][CFB]={"p":r["p_model"],"margin":r["pred_margin"],"total":None}
    for key,expected in (("efficiency",CFB_MODELS[1]),("joint",CFB_MODELS[2])):
        for r in json.loads(files["cfb-"+key+".json"].read_bytes()):
            g=games[r["event_id"]]
            if (g["home_score"]-g["away_score"],g["home_score"]+g["away_score"],timestamp(g["start"]))!=(r["actual_home_margin"],r["actual_total"],timestamp(r["start_time_utc"])):
                raise ValueError("CFB research forecast event mismatch")
            for member,mid in (("baseline",CFB_MODELS[0]),("challenger",expected)):
                c=r[member]
                if c["model_id"]!=mid or c["event_id"]!=g["event_id"]:raise ValueError("CFB research model identity")
                head={"p":c["p_home"],"margin":c["home_margin"],"total":c["total"]}
                if mid in g["models"] and g["models"][mid]!=head:raise ValueError("CFB shared control disagreement")
                g["models"][mid]=head
    quotes=defaultdict(dict)
    for q in pq.read_table(files["cfb-odds.parquet"]).to_pylist():
        if q["book"]!="DraftKings" or q["game_id"] is None:continue
        eid="CFB:"+str(q["game_id"])
        if eid not in native or q["season_type"]!="regular":continue
        n=native[eid]
        if str(q["home_team_id"])!=n["home_id"] or str(q["away_team_id"])!=n["away_id"] or q["season"]!=n["season"]:continue
        prod,side=q["market_type"],q["abbr"]
        if prod=="total":
            side=str(side).lower()
            if side not in ("over","under"):continue
        elif prod in ("money_line","spread"):
            if side not in (n["home_team"],n["away_team"]):continue
            side="home" if side==n["home_team"] else "away"
        else:continue
        quotes[eid].setdefault((prod,side),[]).append(q)
    for eid, qs in quotes.items():
        g=games[eid]
        for prod,sides,fields,line_key in (
            ("money_line",("home","away"),("home_ml","away_ml"),None),
            ("spread",("home","away"),("home_spread_odds","away_spread_odds"),"home_spread"),
            ("total",("over","under"),("over_odds","under_odds"),"total_line")):
            pair=[qs.get((prod,side),[]) for side in sides]
            if any(len(rows)!=1 for rows in pair):continue
            a,b=[rows[0] for rows in pair]
            if line_key:
                if a["lines"] is None or b["lines"] is None or a["lines"]!=(b["lines"] if prod=="total" else -b["lines"]):continue
                g[line_key]=a["lines"]
            if a["odds"] is not None and b["odds"] is not None:
                g[fields[0]],g[fields[1]]=a["odds"],b["odds"]
    return list(games.values())


if __name__=="__main__":
    directory=Path(sys.argv[1])
    manifest=json.loads((HERE/"college_source_receipt.json").read_text())
    for name,extract in (("cfb",cfb),("cbb",cbb)):
        files={}
        for f,info in manifest[name]["inputs"].items():
            path=directory/f
            if sha256(path.read_bytes()).hexdigest()!=info["sha256"]:raise ValueError(f"Unreviewed {f} bytes")
            files[f]=path
        rows=sorted(extract(files),key=lambda r:(r["start"],r["event_id"]))
        if len({r['event_id'] for r in rows})!=len(rows):raise ValueError("Duplicate source events")
        dest=HERE/manifest[name]["output"]
        dest.write_bytes(gzip.compress(json.dumps(rows,sort_keys=True,separators=(",",":"),allow_nan=False).encode(),mtime=0))
        print(dest.name,len(rows),sha256(dest.read_bytes()).hexdigest())
