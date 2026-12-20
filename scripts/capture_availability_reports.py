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


def collect(league, events, root, journal="attempts"):
    rows = {}
    for event in events:
        eid = event["event_id"]
        prefix, number = eid.split(":")
        if prefix.lower()!=league or not number.isdecimal() or eid in rows:
            raise ValueError("AVAILABILITY_SCHEDULE_IDENTITY")
        url=f"https://site.api.espn.com/apis/site/v2/sports/{ROUTES[league]}/summary?event={number}"
        item={"event":{k:event[k] for k in ("event_id","home_id","away_id","home_team","away_team","start_time_utc")}}
        # Keep the census without retrieving in-play or completed event summaries.
        if stamp(event["start_time_utc"]) <= stamp(writer_clock()):
            rows[eid] = {**item, "hold": {"reason": "POST_START"}}
            continue
        attempts = []
        for attempt in range(2):
            if stamp(event["start_time_utc"]) <= stamp(writer_clock()):
                record = {"status":"HELD", "reason":"POST_START"}
                break
            try:
                record = capture(root, league, url)
            except (OSError, TimeoutError) as exc:
                record = {"status":"FAILED", "reason":type(exc).__name__+":"+str(exc)}
            attempts.append(record)
            transient = str(record.get("reason","")).startswith(("TimeoutError:", "IncompleteRead:", "ConnectionResetError:"))
            if not transient or record.get("http_status") in (401,403,429):
                break
        if root is not None:
            write_once(root / journal / (number + ".json"), attempts)
        if record.get("status")=="CAPTURED":
            ref={"path":record["raw_path"], "sha256":record["raw_sha256"]}
            item["team_report"]=put(root,{k:record[k] for k in ("url","final_url","http_status","retrieved_at_utc")} |
                                        {"response":ref})
        else:
            item["hold"] = record
        rows[eid]=item
    return rows


def preflight_holds(bundle, events, day, league, fit_enrolled):
    """Check each scheduled package event before the native writer is invoked."""
    cutoff = stamp(bundle["evaluated_utc"])
    expected = [event for event in events if event["slate_date"] == day]
    ids = {event["event_id"] for event in expected}
    if len(ids) != len(expected) or bundle["league"] != league or set(bundle["events"]) - ids:
        raise ValueError("AVAILABILITY_SCHEDULE_IDENTITY")
    holds = []
    for event in expected:
        if stamp(event["start_time_utc"]) <= cutoff:
            continue
        eid = event["event_id"]
        item = bundle["events"].get(eid, {})
        source_hold = item.get("hold")
        if not source_hold and not item.get("team_report"):
            source_hold = {"reason": "AVAILABILITY_MISSING"}
        if not source_hold and any(item.get("event", {}).get(key) != event[key] for key in
                                   ("event_id", "home_id", "away_id", "home_team", "away_team", "start_time_utc")):
            source_hold = {"reason": "AVAILABILITY_SCHEDULE_BINDING"}
        if source_hold or not fit_enrolled:
            holds.append({"event_id": eid, "away_team": event["away_team"], "home_team": event["home_team"],
                          "start_time_utc": event["start_time_utc"], "evaluation_utc": bundle["evaluated_utc"],
                          "reason": "AVAILABILITY_FIT_UNENROLLED" if not fit_enrolled else source_hold["reason"],
                          "source_hold": source_hold, "team_report": item.get("team_report")})
    return holds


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
    # A dated injury can expire before start. Retain the first observation.
    # Never upgrade an unchanged injury by changing the retrieval clock.
    for eid, item in list(rows.items()):
        if item.get("hold") or stamp(item["event"]["start_time_utc"]) <= stamp(writer_clock()):
            continue
        try:
            report_features(args.output, {"league":league, **item}, writer_clock())
        except (KeyError, TypeError, ValueError) as exc:
            if str(exc) not in ("AVAILABILITY_STALE", "AVAILABILITY_MISSING"):
                continue
            write_once(args.output / "first" / (eid.split(":")[1]+".json"), item)
            replacement = collect(league, [item["event"]], args.output, "refresh")[eid]
            rows[eid] = replacement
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
