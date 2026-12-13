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


def report_age_audit(root, bundle):
    """Report both teams' row ages even when the first rejected entry stops inference.

    This is diagnostic only. The full report_features validator remains mandatory.
    """
    from models.current.availability import REPORT_TTL, load

    rows = []
    for eid, item in bundle["events"].items():
        event = item["event"]
        row = {"event_id": eid, "source_hold": (item.get("hold") or {}).get("reason"),
               "start_time_utc": event["start_time_utc"], "teams": []}
        rows.append(row)
        if not item.get("team_report"):
            row["age_check"] = "NO_CAPTURE"
            continue
        try:
            capture = load(root, item["team_report"])
            source = load(root, capture["response"])
            header = source["header"]
            game, = header["competitions"]
            start = stamp(event["start_time_utc"])
            retrieved = stamp(capture["retrieved_at_utc"])
            teams = {t["homeAway"]: str(t["team"]["id"]) for t in game["competitors"]}
            if (eid != event["event_id"] or eid != bundle["league"].upper() + ":" + str(header["id"])
                    or header["league"]["abbreviation"].lower() != bundle["league"]
                    or start != stamp(game["date"]) or len(game["competitors"]) != 2
                    or teams != {side: str(event[side+"_id"]) for side in ("away", "home")}):
                raise ValueError("EVENT_OR_TEAM_IDENTITY")
            groups = {}
            for group in source.get("injuries") or []:
                key = str(group["team"]["id"])
                if key not in teams.values() or key in groups:
                    raise ValueError("REPORT_TEAM_IDENTITY")
                groups[key] = group.get("injuries") or []
            counts = []
            for side in ("away", "home"):
                tid = teams[side]
                times = [stamp(player["date"]) for player in groups.get(tid, [])]
                counts.append({"team_id": tid, "side": side, "entries": len(times),
                               "expired_at_start": sum(start - t > REPORT_TTL for t in times),
                               "future_at_capture": sum(t > retrieved for t in times),
                               "oldest_utc": min(times).isoformat() if times else None})
            row.update(age_check="COUNTED", teams=counts, retrieved_at_utc=capture["retrieved_at_utc"],
                       source_sha256=capture["response"]["sha256"])
        except (ValueError, TypeError, AttributeError, KeyError, OSError, OverflowError):
            row["age_check"] = "UNVERIFIABLE"
    return {"schema": "sports.report_age_audit.v1", "league": bundle["league"],
            "evaluated_utc": bundle["evaluated_utc"], "fit_supplied": bool(bundle.get("fit")),
            "max_age_seconds": int(REPORT_TTL.total_seconds()), "rows": rows,
            "action_authority": False, "registration_eligible": False}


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
    write_once(args.output/"report-ages.json", report_age_audit(args.output, bundle))
    write_once(args.output/"bundle.json",bundle)
    return 1 if any("hold" in row for row in rows.values()) else 0


if __name__=="__main__":
    raise SystemExit(main())
