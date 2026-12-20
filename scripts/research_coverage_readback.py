"""Read-only daily evidence report. Never a production card or a registry writer."""
import argparse
import hashlib
import json
from datetime import timedelta
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo
import numpy as np

LEAGUES=("cbb","nba","nhl","nfl","cfb","mlb","wnba","mls")
STAGES=("raw-operational","raw-recovery")+LEAGUES
PT=ZoneInfo("America/Los_Angeles")
def need(ok,reason):
    if not ok: raise ValueError(reason)
def stamp(s):
    t=datetime.fromisoformat(s.replace("Z","+00:00"))
    need(t.tzinfo is not None,"NAIVE_TIME")
    return t.astimezone(timezone.utc)
def digest(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for b in iter(lambda:f.read(1048576),b""):h.update(b)
    return h.hexdigest()
def read(p):return json.loads(Path(p).read_bytes())
def member(root,name,manifest):
    p=(root/name).resolve()
    need(name in manifest and p.is_relative_to(root.resolve()) and p.is_file() and not (root/name).is_symlink(),"UNBOUND_MEMBER:"+str(name))
    need(digest(p)==manifest[name],"MEMBER_DIGEST:"+name)
    return p
def manifest(root,name="stage_manifest.json"):
    m=read(root/name)
    need(isinstance(m,dict) and bool(m),"EMPTY_MANIFEST")
    actual={str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and p!=root/name}
    need(actual==set(m) and not any(p.is_symlink() for p in root.rglob("*")),"MEMBER_CENSUS")
    for n in m:member(root,n,m)
    return m
def receipt(root,label,day,run,attempt,sha):
    m=manifest(root);r=read(member(root,"stage_receipt.json",m))
    need((r["schema"],r["stage"],r["date"],str(r["run_id"]),str(r["run_attempt"]),r["code_sha"])==
         ("sports.daily_card_stage.v1",label,day,str(run),str(attempt),sha),"STAGE_IDENTITY")
    p=r["producer"]
    need((str(p["run_id"]),str(p["run_attempt"]),p["commit"],p["execution"])==(str(run),str(attempt),sha,"github_actions"),"PRODUCER_IDENTITY")
    need(r["action_authority"] is False and type(r["official_units"]) is int and r["official_units"]==0 and r["qualification"]=="NO_PICK","AUTHORITY")
    need(stamp(r["started_at_utc"])<=stamp(r["finished_at_utc"]),"STAGE_CLOCK")
    return r,m
def identity(e):
    c,=e["competitions"]
    sides={v["homeAway"]:v["team"] for v in c["competitors"]}
    need(set(sides)=={"home","away"} and len(c["competitors"])==2 and str(c["id"])==str(e["id"]),"EVENT_IDENTITY")
    return (str(e["id"]),stamp(e["date"]),str(sides["home"]["id"]),str(sides["away"]["id"]))
def provider_inventory(root,r,m):
    from scripts.recovery_capture import ROUTES
    prefix=r["bundle"]+"/";day=r["date"]
    need(prefix==day+"/operational/","BUNDLE_SCOPE")
    need(digest(member(root,prefix+"manifest.json",m))==r["bundle_manifest_sha256"],"BUNDLE_HASH")
    bm=read(root/(prefix+"manifest.json"))
    need(bm=={k[len(prefix):]:v for k,v in m.items() if k.startswith(prefix) and k!=prefix+"manifest.json"},"BUNDLE_MEMBER_CENSUS")
    report=read(member(root,prefix+"report.json",m))
    need(report["date"]==day and report["source_capture_only"] is True and report["action_authority"] is False,"SOURCE_SCOPE")
    events=read(member(root,prefix+"events.json",m));result={}
    for league,records in events.items():
        if league not in LEAGUES:continue
        # Three adjacent UTC scoreboard requests are the dated provider scope.
        wanted={(datetime.fromisoformat(day)+timedelta(days=i)).strftime("%Y%m%d") for i in (-1,0,1)}
        bound={};clocks=[];seen=set();fixtures={}
        for s in report["sources"]:
            if s.get("league")!=league or s.get("kind")!="schedule":
                continue
            url=urlsplit(s["url"])
            query=parse_qs(url.query,keep_blank_values=True)
            d=query.get("dates",[""])[0]
            if d not in wanted:
                continue
            need(url.scheme=="https" and url.netloc=="site.api.espn.com" and
                 url.path==f"/apis/site/v2/sports/{ROUTES[league]}/scoreboard" and
                 query=={"dates":[d],"limit":["1000"]} and d not in seen,"SCHEDULE_REQUEST_IDENTITY")
            seen.add(d)
            need(s["status"]=="CAPTURED" and s["http_status"]==200 and s["url"]==s["final_url"],"SOURCE_FAILED:"+league)
            raw=member(root,prefix+s["raw_path"],m)
            need(digest(raw)==s["raw_sha256"],"SOURCE_HASH")
            body=read(raw);need(isinstance(body.get("events"),list) and not body.get("error") and not body.get("errors"),"SOURCE_SCHEMA")
            need(len(body["events"])<1000,"PAGINATION_UNPROVEN")
            t=stamp(s["retrieved_at_utc"])
            need(stamp(s["requested_at_utc"])<=t<=stamp(r["finished_at_utc"]),"SOURCE_CLOCK")
            clocks.append(t)
            batch=set()
            for e in body["events"]:
                ident=identity(e)
                need(ident[0] not in batch and ident[2]!=ident[3],"DUPLICATE_OR_INVALID_PROVIDER_ID")
                batch.add(ident[0])
                if ident[1].astimezone(PT).date().isoformat()!=day:continue
                if ident[0] in bound:need(bound[ident[0]]==ident,"SOURCE_EVENT_CONFLICT")
                bound[ident[0]]=ident
                teams={v["homeAway"]:v["team"]["displayName"] for v in e["competitions"][0]["competitors"]}
                fixtures[league.upper()+":"+ident[0]]=[ident[1].isoformat(),*ident[2:],teams["home"],teams["away"],s["raw_sha256"]]
        observed={}
        for eid,rec in records.items():
            ident=identity(rec["event"])
            if ident[1].astimezone(PT).date().isoformat()!=day:continue
            need(str(eid)==ident[0],"NORMALIZED_EVENT_ID")
            observed[str(eid)]=ident
        need(bound==observed,"PROVIDER_CENSUS_MISMATCH:"+league)

        result[league]={"scope":"CAPTURED_PROVIDER_ONLY","source_window_complete":seen==wanted,"fixtures":fixtures,
                       "count":len(bound) if seen==wanted else None,"event_ids":sorted(bound),
                       "earliest_capture_utc":min(clocks).isoformat() if clocks else None}
    return result
def paired_stats(home,away,league):
    need(home.ndim==away.ndim==1 and home.shape==away.shape and 0<len(home)<=1000000 and
         all(a.dtype.kind in "iu" and int(a.min())>=0 and int(a.max())<=2**30 for a in (home,away)),"SCORE_ARRAY_DOMAIN")
    h,a=home.astype("int64"),away.astype("int64")
    if league in {"cbb","nba","wnba","nhl","mlb","cfb"}:need(np.all(h!=a),"FINAL_TIE_UNSUPPORTED")
    margin,total=h-a,h+a
    need(np.all((margin-total)%2==0) and np.all(np.abs(margin)<=total),"SCORE_LATTICE")
    _,count=np.unique(np.column_stack((h,a)),axis=0,return_counts=True)
    ess=float(len(h)**2/(count.astype("float64")@count.astype("float64")))
    return {"count":len(h),"distinct_pairs":len(count),"effective_support":ess,
            "home_win_sample":float((h>a).mean()),"tie_sample":float((h==a).mean()),
            "context_status":("STRUCTURAL_CONTEXT_ONLY" if len(count)>=250 else "LOW_SUPPORT_HOLD")
              if league in {"nba","cbb","wnba"} else "LEAGUE_SUPPORT_PROFILE_UNVALIDATED",
            "predictive_joint_scorecard_allowed":False,"new_quote_ladder_allowed":False,
            "ot_mechanism_verified":False}
def cdf_gap(values,law):
    support=np.asarray(law["support"]);p=np.asarray(law["masses"],dtype=float)
    need(support.ndim==1 and p.shape==support.shape and len(p)>0 and np.all(np.diff(support)>0)
         and np.isfinite(p).all() and (p>=0).all() and abs(p.sum()-1)<1e-8,"LAW_DOMAIN")
    need(np.isin(values,support).all(),"DRAW_OUTSIDE_LAW")
    s=np.sort(values);q=np.searchsorted(s,support,side="right")/len(s)
    return float(np.max(np.abs(q-np.cumsum(p))))
def match_rows(rows, fixtures):
    by_id = {f["event_id"]:f for f in fixtures}
    need(len(by_id)==len(fixtures),"DUPLICATE_FIXTURE")
    for row in rows:
        f=by_id.get(row["event_id"])
        need(f is not None and all(row[k]==f[k] for k in ("home_team","away_team"))
             and stamp(row["start_time_utc"])==stamp(f["start_time_utc"]),"FIXTURE_IDENTITY")


def check_model_identity(league, rows):
    """Preserve native identities without admitting a substitute on a hold."""
    from pipelines.cards.selection import select
    generated = [x for x in rows if x.get("forecast_status") == "FORECAST_GENERATED"]
    if not generated:
        return
    if league == "cbb":
        expected = "cbb.men.d1.opponent_adjusted_score_residual.v1.research"
    elif league == "mls":
        from models.current.baseline import IDS
        expected = IDS[league]
    elif league in {"nba", "nhl"}:
        from models.current.availability import ENROLLED_FITS, IDS
        need(bool(ENROLLED_FITS[league]), "AVAILABILITY_FIT_UNENROLLED")
        expected = IDS[league]
    elif league == "cfb":
        # The current shared package selects the regular FBS profile.
        expected = select(league, week=2, division="FBS_VS_FBS")["default_model_id"]
    else:
        expected = select(league)["default_model_id"]
    need(all(x["model_id"] == expected for x in generated), "UNREVIEWED_MODEL")


def check_card_bindings(root,r,m,c):
    from scripts.forecast_provenance import stage_evidence
    from scripts.daily_card_workflow import nfl_schedule, CBB_COMMIT
    name="stage-provenance.json"
    saved=read(member(root,name,m))
    need(r["provenance_sha256"]==m[name] and saved==stage_evidence(root,r,c),"STAGE_PROVENANCE")
    rows=c["forecasts"]
    check_model_identity(r["stage"],rows)
    scheduled=c["scheduled" if r["stage"]=="cbb" else "scheduled_game_count"]
    generated={x["event_id"] for x in rows if x.get("forecast_status")=="FORECAST_GENERATED"}
    need(type(scheduled) is int and type(r["native_scheduled"]) is int and
         len(rows)==scheduled==r["native_scheduled"] and type(r["native_forecast_count"]) is int
         and len(generated)==r["native_forecast_count"] and generated==set(r["verified_event_ids"]),
         "NATIVE_COUNT_OR_ID")
    if r["stage"]=="cbb":
        name="reconciliation/schedule-"+r["date"].replace("-","")+".json"
        slate=read(member(root,name,m))
        need(r["cbb_code_sha"]==CBB_COMMIT and r["reconciled_schedule_sha256"]==m[name]
             and slate["date"]==r["date"].replace("-","") and slate["timezone"]==PT.key,"CBB_SCHEDULE")
        match_rows(rows,slate["events"])
        match_rows(rows,r["fixture_dispositions"])
        need(generated=={x["event_id"] for x in r["fixture_dispositions"] if x["disposition"]=="FORECAST_GENERATED"},
             "CBB_DISPOSITION_STATUS")
    if r["stage"]=="nfl":
        from scripts.daily_nfl_recovery import CHECKOUT_SHA, SEED_ID, WRAPPER_SHA256
        need((r["required_checkout_sha"],r["reviewed_seed_id"],r["required_trace_wrapper_sha256"]) ==
             (CHECKOUT_SHA,SEED_ID,WRAPPER_SHA256), "NFL_NATIVE_PINS")
        op=root.parent/("evidence-raw-operational-{date}-{run_id}-{run_attempt}".format(**r))/r["date"]/"operational"
        games,*_,proof=nfl_schedule(op,r["date"],cutoff=stamp(r["started_at_utc"]))
        need(read(member(root,"schedule.json",m))==dict(date=r["date"],games=games,**proof)
             and all(r[k]==v for k,v in proof.items()),"NFL_SCHEDULE")
        match_rows(rows,games)


def cbb_replay_tolerance(receipt, card, verification, generated):
    """A verified empty replay can describe holds, never certify a prediction."""
    v = verification
    n = len(generated)
    size = len(card["forecasts"])
    expected = (
        (v, "frozen_rows", size), (card, "forecast_count", n),
        (v, "forecasts_replayed", n), (v, "paired_draws_replayed", n * 100000),
        (receipt, "retained_paired_draws_verified", n * 100000),
        (receipt, "held_or_excluded_rows", size - n),
    )
    need(all(type(obj.get(k)) is int and obj[k] == count for obj, k, count in expected),
         "CBB_REPLAY_COUNTS")
    tol = v["simultaneous_dkw_99pct_tolerance"]
    err = v["max_absolute_margin_or_total_cdf_error"]
    need(type(tol) in (int, float) and type(err) in (int, float)
         and 0 <= err <= tol <= .02 and (tol > 0) == bool(n), "VERIFIER_TOLERANCE")
    if not n:
        need(size > 0 and receipt["status"] == "PARTIAL_NATIVE_OUTPUT"
             and receipt["verified_event_ids"] == [] and receipt["native_forecast_count"] == 0
             and all(row.get("forecast_status") == "UNAVAILABLE" and
                     isinstance(row.get("reason"), str) and row["reason"].strip()
                     for row in card["forecasts"]), "CBB_EMPTY_REPLAY")
        reasons = {row["event_id"]: row["reason"] for row in card["forecasts"]}
        need(all(x.get("native_reason") == reasons[x["event_id"]]
                 and isinstance(x.get("disposition"), str) and x["disposition"].strip()
                 and x["disposition"] != "FORECAST_GENERATED"
                 for x in receipt["fixture_dispositions"]), "CBB_EMPTY_DISPOSITIONS")
    return tol


def read_card(root,r,m):
    from scripts.daily_card_workflow import check_generated_ids, verify_draws
    from scripts.card_simulation_view import samples
    from scripts.ranking_approvals import research_only
    path=member(root,r["card"],m);need(digest(path)==r["card_sha256"],"CARD_HASH")
    c=read(path);research_only(c)
    need((c.get("date") or c.get("card_date"))==r["date"],"CARD_DATE")
    need(c["league"].lower()==r["stage"],"CARD_LEAGUE")
    cutoff,writer=stamp(c["as_of_utc"]),stamp(c["generated_at_utc"])
    need(cutoff<=writer<=stamp(r["finished_at_utc"]),"CARD_CLOCK")
    check_generated_ids(r,c)
    check_card_bindings(root,r,m,c)
    ids={x["event_id"] for x in c["forecasts"]};eligible=set(r["verified_event_ids"])
    need(len(ids)==len(c["forecasts"]) and eligible<=ids,"CARD_EVENT_CENSUS")
    generated={x["event_id"] for x in c["forecasts"] if x.get("forecast_status")=="FORECAST_GENERATED"}
    need(eligible<=generated,"VERIFIED_ROW_NOT_GENERATED")
    if r["stage"]=="cbb":
        need({x["event_id"] for x in r["fixture_dispositions"]}==ids and
             len(r["fixture_dispositions"])==len(ids),"CBB_DISPOSITION_CENSUS")
        v=read(member(root,"verification.json",m))
        need(v["status"]=="PASS" and v["card_sha256"]==r["card_sha256"],"CBB_VERIFIER")
        tol=cbb_replay_tolerance(r,c,v,generated)
        dispositions={x["event_id"]:x["disposition"] for x in r["fixture_dispositions"]}
    else:
        v=verify_draws(path,r["date"],r["stage"])
        need(set(v["verified_event_ids"])==eligible and v["retained_winner_draws_verified"]==r["retained_winner_draws_verified"],"WINNER_READBACK_CENSUS")
    rows=[]
    for row in c["forecasts"]:
        eid=row["event_id"]
        rec={"event_id":eid,"away":row.get("away_team"),"home":row.get("home_team"),"start":row["start_time_utc"],
             "status":"NO_VERIFIED_PREGAME","reason":row.get("reason"),"winner_draws":None,"paired_scores":None}
        if r["stage"]=="cbb":
            rec["disposition"]=dispositions[eid]
        if eid in eligible:
            research_only(row)
            need(writer<stamp(row["start_time_utc"]),"WRITER_AFTER_START")
            rec["status"]="RETAINED_WINNER_EVIDENCE_READBACK"
            rec["model_id"]=row["model_id"]
            if r["stage"]=="cbb":
                h,a,n,*_=samples("cbb",row,r,root,m,c["as_of_utc"])
                rec["paired_scores"]=paired_stats(h,a,"cbb")
                need(n==100000==len(h) and abs(rec["paired_scores"]["home_win_sample"]-row["p_home_win_sim"])<1e-12,"CBB_WINNER_FREQUENCY")
                H,A=h.astype("int64"),a.astype("int64")
                for name,values in (("margin",H-A),("total",H+A)):
                    need(cdf_gap(values,row["distributions"][name])<=tol,"CBB_LAW_DIVERGENCE:"+eid)
                law=row["distributions"]["margin"]
                need(abs(sum(p for x,p in zip(law["support"],law["masses"]) if x>0)-row["p_home_win"])<1e-9,"CBB_WINNER_LAW")
                rec.update(winner_draws=n,home_win=row["p_home_win"],sim_home_win=row["p_home_win_sim"],
                           home_margin=row["home_margin"],total=row["total"],status="RETAINED_PAIRED_SCORE_READBACK")
            else:
                rec["winner_draws"]=c["simulation_count"]
                rec.update(model_winner=row.get("model_winner"),model_p=row.get("model_p"),sim_p=row.get("sim_p"))
                try:
                    h,a,n,*_=samples(r["stage"],row,r,root,m,c["as_of_utc"])
                    need(type(n) is int and n==len(h)==c["simulation_count"],"JOINT_DRAW_COUNT")
                    rec["paired_scores"]=paired_stats(h,a,r["stage"])
                except (ValueError,KeyError,OSError,TypeError) as e:
                    rec["paired_score_reason"]=str(e)
        rows.append(rec)
    if r["stage"]=="cbb":
        need(sum((x["paired_scores"] or {}).get("count",0) for x in rows)==r["retained_paired_draws_verified"],"CBB_PAIRED_DRAW_CENSUS")
    return rows
CARD_STATUSES={"VERIFIED_NATIVE_OUTPUT","PARTIAL_NATIVE_OUTPUT","PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT"}
HELD={"AVAILABILITY_FIT_UNENROLLED","AVAILABILITY_SOURCE_HELD"}
UNKNOWN="MISSING_OR_INVALID_ARTIFACT"


def validate_status(root,r,m):
    from scripts.daily_card_workflow import check_stage_status, EMPTY_PROVIDER, EMPTY_FBS_STATUS
    from scripts.forecast_provenance import check_producer
    check_producer(r["producer"])
    need(r["producer"]["code_changes_sha256"] is None,"UNCOMMITTED_PRODUCER")
    label,status=r["stage"],r["status"]
    if r.get("research_only"):
        need(r["research_only"] is True and all(r.get(k) is False for k in
             ("market_overlay", "official_release", "registration_eligible", "publication_eligible"))
             and not any(k in r for k in ("nfl_product_index","fallback_preview")), "RESEARCH_ONLY_SCOPE")
    allowed=CARD_STATUSES|HELD|{EMPTY_PROVIDER,EMPTY_FBS_STATUS,"NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE",
                                "POST_START_NO_NEW_FORECAST","BLOCKED_OR_FAILED"}
    need(status in ({"ACQUIRED","BLOCKED_OR_FAILED"} if label.startswith("raw-") else allowed),"UNSUPPORTED_STATUS")
    need(bool(r.get("card"))==(status in CARD_STATUSES),"CARD_STATUS")
    if not r.get("card"):
        need(type(r.get("native_forecast_count",0)) is int and r.get("native_forecast_count",0)==0
             and not any(r.get(k) for k in ("verified_event_ids","retained_winner_draws_verified",
                                           "retained_paired_draws_verified","provenance_sha256")),"COUNT_WITHOUT_CARD")
    if status=="BLOCKED_OR_FAILED":
        need(bool(r.get("reason")),"MISSING_FAILURE_REASON")
        return
    check_stage_status(root,r,m)
    if status in HELD:
        need(label in {"nba","nhl"} and r.get("native_forecast_count")==0 and r.get("fixture_inventory")
             and r.get("availability_holds"),"AVAILABILITY_EVIDENCE")
        member(root,r["source_bundle"],m)
    if status=="POST_START_NO_NEW_FORECAST":
        need(label=="nfl" and r.get("native_forecast_count")==0 and r["native_scheduled"]>0,"POST_START_EVIDENCE")


def availability_blockers(root, receipt, members, holds, fixtures):
    """Read both preflight failures. A reported source status never grants clearance."""
    bundle = read(member(root, receipt["source_bundle"], members))
    evaluated = stamp(bundle["evaluated_utc"])
    need(bundle["league"] == receipt["stage"] and
         stamp(receipt["started_at_utc"]) <= evaluated <= stamp(receipt["finished_at_utc"]),
         "HOLD_BUNDLE_IDENTITY")
    by_id = {f["event_id"]: f for f in fixtures}
    need(set(bundle["events"]) <= set(by_id), "HOLD_BUNDLE_SCOPE")
    no_fit = receipt["status"] == "AVAILABILITY_FIT_UNENROLLED"
    need(no_fit == ("fit" not in bundle), "HOLD_FIT_STATUS")
    expected = {key for key, item in bundle["events"].items()
                if stamp(by_id[key]["start_time_utc"]) > evaluated and
                (no_fit or item.get("hold") or not item.get("team_report"))}
    need(expected <= set(holds), "HOLD_CENSUS_INCOMPLETE")
    result = {}
    for key, record in holds.items():
        item = bundle["events"].get(key, {})
        need(stamp(record["evaluation_utc"]) == evaluated < stamp(by_id[key]["start_time_utc"])
             and item.get("team_report") == record.get("team_report"), "HOLD_CAPTURE_BINDING")
        source = item.get("hold")
        if not source and not item.get("team_report"):
            source = {"reason": "AVAILABILITY_MISSING"}
        if not source:
            event = item.get("event", {})
            if (any(str(event.get(k)) != str(by_id[key][k]) for k in
                    ("event_id", "home_id", "away_id", "home_team", "away_team")) or
                    stamp(event["start_time_utc"]) != stamp(by_id[key]["start_time_utc"])):
                source = {"reason": "AVAILABILITY_SCHEDULE_BINDING"}
        need(record.get("source_hold") == source, "HOLD_SOURCE_MISMATCH")
        reason = source["reason"] if source else None
        need(record["reason"] == (receipt["status"] if no_fit else reason), "HOLD_REASON_MISMATCH")
        result[key] = {"availability_fit_unenrolled": no_fit,
                       "availability_source_hold": reason,
                       "availability_evaluated_utc": record["evaluation_utc"]}
    return result


def replay_availability_sources(root, receipt, members, fixtures, blockers):
    """Validate retained NBA/NHL evidence at the original clock, without inference.

    Coverage and injury freshness are independent. A failed acquisition cannot
    supply dates, and a verified report alone cannot establish model consumption.
    """
    from models.current import availability

    path = member(root, receipt["source_bundle"], members)
    bundle = read(path)
    evaluated = stamp(bundle["evaluated_utc"])
    started = stamp(receipt["started_at_utc"])
    league = receipt["stage"]

    def evidence(ref, folder, suffix=""):
        sha = ref["sha256"]
        need(isinstance(sha, str) and len(sha) == 64 and
             ref["path"] == f"{folder}/{sha}{suffix}", "HOLD_REFERENCE_PATH")
        name = str((path.parent / ref["path"]).relative_to(root.resolve()))
        file = member(root, name, members)
        need(members[name] == sha, "HOLD_REFERENCE_HASH")
        return read(file)

    if "fit" in bundle:
        fit = bundle["fit"]
        evidence(fit, "availability/evidence")
        need(fit["sha256"] in availability.ENROLLED_FITS[league], "HOLD_UNREVIEWED_FIT")

    for fixture in fixtures:
        eid = fixture["event_id"]
        start = stamp(fixture["start_time_utc"])
        if start <= evaluated or fixture.get("reason"):
            continue
        item = bundle["events"].get(eid, {})
        if not item or not item.get("team_report"):
            need(eid in blockers and blockers[eid]["availability_source_hold"],
                 "HOLD_MISSING_CAPTURE_UNREPORTED")
            blockers[eid]["availability_replay"] = "NO_REPORT_CAPTURED"
            continue

        event = item["event"]
        need(all(str(event[k]) == str(fixture[k]) for k in
                 ("event_id", "home_id", "away_id", "home_team", "away_team")) and
             stamp(event["start_time_utc"]) == start, "HOLD_EVENT_BINDING")
        capture = evidence(item["team_report"], "availability/evidence")
        body = evidence(capture["response"], "raw", ".json")
        received = stamp(capture["retrieved_at_utc"])
        need(started <= received <= evaluated, "HOLD_REPORT_CLOCK")
        try:
            availability.report_features(path.parent, {"league":league, "event":event,
                                         "team_report":item["team_report"]}, bundle["evaluated_utc"])
            refusal = None
        except (KeyError, TypeError, ValueError) as exc:
            refusal = str(exc)
        need(refusal == (item.get("hold") or {}).get("reason"), "HOLD_REPORT_REPLAY")
        if eid not in blockers:
            need(refusal is None, "HOLD_CENSUS_INCOMPLETE")
            continue
        rec = blockers[eid]
        rec.update(availability_replay="REFUSAL_REPRODUCED" if refusal else "SOURCE_VERIFIED_ONLY",
                   availability_body_sha256=capture["response"]["sha256"],
                   availability_capture_age_seconds=(evaluated - received).total_seconds(),
                   availability_used=False)
        if refusal not in (None, "AVAILABILITY_STALE"):
            continue
        # Reproduce time failure separately from the six-hour capture TTL.
        # Invalid individual dates never count as recent observations.
        dates = []
        invalid = 0
        for group in body.get("injuries") or []:
            for player in group.get("injuries") or []:
                try:
                    dates.append(stamp(player["date"]))
                except (AttributeError, KeyError, ValueError, TypeError):
                    invalid += 1
        rec.update(availability_statuses_dated=len(dates),
                   availability_statuses_undated=invalid,
                   availability_statuses_future=sum(d > received for d in dates),
                   availability_statuses_expired_at_start=sum(
                       start - d > availability.REPORT_TTL for d in dates),
                   availability_capture_expired=evaluated - received > availability.CAPTURE_TTL)


def stage_report(root,label,day,run,attempt,sha):
    r,m=receipt(root,label,day,run,attempt,sha)
    validate_status(root,r,m)
    s={"receipt_status":r["status"],"reason":r.get("reason"),"receipt_sha256":digest(root/"stage_receipt.json"),
       "manifest_sha256":digest(root/"stage_manifest.json"),"members":len(m),"producer_reported_forecasts":r.get("native_forecast_count"),
       "fixture_rows":[],"source_readiness":"FEATURE_READINESS_UNPROVEN","native_issuance":False}
    if label=="raw-operational" and r["status"]=="ACQUIRED":
        s["provider_inventory"]=provider_inventory(root,r,m)
    if r.get("card"):
        s["fixture_rows"]=read_card(root,r,m)
    if r.get("fixture_inventory"):
        p=member(root,r["fixture_inventory"],m);need(digest(p)==r["fixture_inventory_sha256"],"INVENTORY_HASH")
        inv=read(p);need(inv["date"]==day and inv["league"]==label and inv["action_authority"] is False,"INVENTORY_ID")
        need(len({x["event_id"] for x in inv["fixtures"]})==len(inv["fixtures"]),"DUPLICATE_INVENTORY")
        s["provider_fixture_ids"]=[x["event_id"] for x in inv["fixtures"]]
        s["fixture_identity"]={x["event_id"]:[stamp(x["start_time_utc"]).isoformat(),str(x["home_id"]),
            str(x["away_id"]),x["home_team"],x["away_team"],x["source_sha256"]] for x in inv["fixtures"]}
        if r.get("card"):
            match_rows(read(root/r["card"])["forecasts"],inv["fixtures"])
        if not s["fixture_rows"]:
            holds={}
            blockers={}
            if r.get("availability_holds"):
                records=read(member(root,r["availability_holds"],m))
                match_rows(records,inv["fixtures"])
                holds={h["event_id"]:h for h in records}
                need(records and len(records)==len(holds) and all(h["reason"] for h in records),"HOLD_CENSUS")
                if r["status"] in HELD:
                    blockers = availability_blockers(root, r, m, holds, inv["fixtures"])
                    replay_availability_sources(root, r, m, inv["fixtures"], blockers)
                    reasons = [b["availability_source_hold"] for b in blockers.values() if b["availability_source_hold"]]
                    s["availability_source_hold_counts"] = {why: reasons.count(why) for why in sorted(set(reasons))}
                    s["availability_fit_unenrolled_count"] = sum(b["availability_fit_unenrolled"] for b in blockers.values())
            s["fixture_rows"]=[{**blockers.get(x["event_id"], {}), "event_id":x["event_id"],"home":x["home_team"],"away":x["away_team"],"start":x["start_time_utc"],
                                "status":"NO_VERIFIED_PREGAME","reason":x.get("reason") or holds.get(x["event_id"],{}).get("reason") or r["status"],
                                "winner_draws":None,"paired_scores":None} for x in inv["fixtures"]]
    if r["status"]=="BLOCKED_OR_FAILED" or label.startswith("raw-"):
        return dict(s,winner_rows_readback=None,winner_draws_readback=None,paired_score_draws_readback=None)
    s["winner_draws_readback"]=sum(x["winner_draws"] or 0 for x in s["fixture_rows"])
    s["paired_score_draws_readback"]=sum((x["paired_scores"] or {}).get("count",0) for x in s["fixture_rows"])
    if any(x["winner_draws"] and not x["paired_scores"] for x in s["fixture_rows"]):
        s["paired_score_draws_readback"]=None
    s["winner_rows_readback"]=sum(x["winner_draws"] is not None for x in s["fixture_rows"])
    return s
def build(inputs,day,run,attempt,sha,asof):
    # Unknown/missing stages remain unknown, not zero-game successes.
    stages={}
    for label in STAGES:
        p=inputs/f"evidence-{label}-{day}-{run}-{attempt}"
        try:stages[label]=stage_report(p,label,day,run,attempt,sha)
        except Exception as e:
            stages[label]={"receipt_status":UNKNOWN,"reason":type(e).__name__+":"+str(e),"fixture_rows":[],
                           "winner_rows_readback":None,"winner_draws_readback":None,"paired_score_draws_readback":None}
    provider=stages["raw-operational"].get("provider_inventory",{})
    for league in LEAGUES:
        p=provider.get(league);s=stages[league]
        s["provider_scope"]=p
        complete=p and p["source_window_complete"]
        if "fixture_identity" in s:
            s["provider_identity_match"]=bool(complete and s["fixture_identity"]==p["fixtures"])
        if s.get("provider_identity_match") is False or (
            (league=="nfl" and s["winner_rows_readback"] is not None or
             s["receipt_status"]=="NO_SCHEDULED_EVENTS_IN_CAPTURED_PROVIDER_SCOPE") and not complete):
            stages[league]={"receipt_status":UNKNOWN,"reason":"PROVIDER_IDENTITY_OR_SCOPE","provider_scope":p,
                            "fixture_rows":[],"winner_rows_readback":None,"winner_draws_readback":None,
                            "paired_score_draws_readback":None,"provider_identity_match":False}
            continue
        if complete and p["earliest_capture_utc"]:
            age=(stamp(asof)-stamp(p["earliest_capture_utc"])).total_seconds()
            s["source_age_seconds"]=age
            s["source_readiness"]="SOURCE_CAPTURE_FRESH_FEATURES_UNPROVEN" if 0<=age<=21600 else "SOURCE_CAPTURE_STALE_OR_FUTURE"
    def total(field):
        values=[stages[k][field] for k in LEAGUES]
        return None if None in values else sum(values)
    winners=[k for k in LEAGUES if stages[k]["winner_rows_readback"] is not None]
    pairs=[k for k in LEAGUES if stages[k]["paired_score_draws_readback"] is not None]
    return {"schema":"sports.daily_research_coverage_readback.v1","date":day,"source_run_id":str(run),"source_run_attempt":str(attempt),
            "source_code_sha":sha,"observed_at_utc":asof,"status":"RESEARCH_EVIDENCE_ONLY_NOT_DELIVERY",
            "full_slate_certified":False,"official_release":False,"production_card":False,"registration_eligible":False,"feature_readiness_installed":False,
            "action_authority":False,"market_overlay":False,"official_units":0,"qualification":"NO_PICK","stages":stages,
            "verified_winner_rows":total("winner_rows_readback"),
            "verified_paired_score_draws":total("paired_score_draws_readback"),
            "winner_leagues_counted":winners,"paired_leagues_counted":pairs,
            "observed_winner_rows":sum(stages[k]["winner_rows_readback"] for k in winners) if winners else None,
            "observed_paired_score_draws":sum(stages[k]["paired_score_draws_readback"] for k in pairs) if pairs else None}
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--inputs",type=Path,required=True);p.add_argument("--date",required=True);p.add_argument("--run-id",required=True)
    p.add_argument("--attempt",required=True);p.add_argument("--producer-sha",required=True);p.add_argument("--output",type=Path,required=True)
    a=p.parse_args();r=build(a.inputs,a.date,a.run_id,a.attempt,a.producer_sha,datetime.now(timezone.utc).isoformat())
    a.output.mkdir(parents=True,exist_ok=False)
    with (a.output/"research-coverage.json").open("x") as f:json.dump(r,f,indent=2,sort_keys=True,allow_nan=False)
    lines=["# Research evidence only — not a production card","",f"Source run {r['source_run_id']} · {r['date']}","",
           "| Stage | Receipt status | Winner rows read back | Paired draws read back |","|---|---|---:|---:|"]
    for k,s in r["stages"].items():
        lines.append("| "+k+" | "+s["receipt_status"]+" | "+str(s.get("winner_rows_readback"))+" | "+str(s.get("paired_score_draws_readback"))+" |")
    from scripts.daily_research_board import render
    lines.extend(render(r))
    lines.extend(["","No release, registration, official units or delivery clearance. Unknown counts remain unknown."])
    (a.output/"research-coverage.md").write_text("\n".join(lines)+"\n")
    print(json.dumps({k:v for k,v in r.items() if k!="stages"}))
if __name__=="__main__":main()
