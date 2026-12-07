"""Capture event-specific NBA/NHL player-status source bytes for the availability candidate."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from models.current.availability import IDS, put, report_features
from models.common.discrete_research import writer_clock, stamp
from scripts.prepare_rosters import capture, write_once
from sports.rosters import ROUTES


def collect(league, events, root):
    rows = {}
    for event in events:
        eid = event["event_id"]
        prefix, number = eid.split(":")
        if prefix.lower()!=league or not number.isdecimal() or eid in rows:
            raise ValueError("AVAILABILITY_SCHEDULE_IDENTITY")
        url=f"https://site.api.espn.com/apis/site/v2/sports/{ROUTES[league]}/summary?event={number}"
        record=capture(root,league,url)
        item={"event":{k:event[k] for k in ("event_id","home_id","away_id","home_team","away_team","start_time_utc")}}
        if record.get("status")=="CAPTURED":
            ref={"path":record["raw_path"], "sha256":record["raw_sha256"]}
            item["team_report"]=put(root,{k:record[k] for k in ("url","final_url","http_status","retrieved_at_utc")} |
                                        {"response":ref})
        else:
            item["hold"] = record
        rows[eid]=item
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package",type=Path,required=True,help="Native current team-state and schedule package")
    parser.add_argument("--fit",type=Path,help="Optional enrolled fit. Acquisition retains source receipts even while fitting is held")
    parser.add_argument("--date",required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    pkg=json.loads(args.package.read_bytes())
    league=pkg["league"]
    if league not in IDS or args.date not in pkg["covered_dates"]:
        parser.error("The native package must cover the requested date and league")
    args.output.mkdir(parents=True,exist_ok=False)
    rows=collect(league,[e for e in pkg["events"] if e["slate_date"]==args.date],args.output)
    cutoff = writer_clock()
    for item in rows.values():
        if item.get("hold"):
            continue
        if stamp(item["event"]["start_time_utc"]) <= stamp(cutoff):
            item["hold"] = {"reason":"POST_START"}
            continue
        try:
            report_features(args.output,{"league":league,**item},cutoff)
        except (ValueError,KeyError,TypeError) as exc:
            item["hold"] = {"reason":str(exc)}
    bundle = {"league":league,"events":rows,"evaluated_utc":cutoff}
    if args.fit is not None:
        bundle["fit"] = put(args.output,args.fit.read_bytes())
    write_once(args.output/"bundle.json",bundle)
    return 1 if any("hold" in row for row in rows.values()) else 0


if __name__=="__main__":
    raise SystemExit(main())
