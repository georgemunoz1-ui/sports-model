"""Read-only research extensions to the daily NFL stage and evidence readback."""
import json
from pathlib import Path

from . import empirical
from .graded import ledger_screen

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = dict(status="RED/HOLD", qualification="NO_PICK", action_authority=False,
                official_units=0, market_overlay=False, registration_eligible=False,
                publication_eligible=False)
ERRORS = (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError, ArithmeticError)


def stage_diagnostics(day, inputs, stage, path):
    """Seal supplemental evidence separately. Do not edit the recovered native card."""
    from scripts.nfl_personnel_evidence import build_personnel
    from scripts.nfl_contract_products import build_joint_stage
    card = json.loads(path.read_bytes())
    if not card.get("forecasts") or not card.get("as_of_utc"):
        return dict(nfl_joint_error="NO_FORECAST_ROWS_OR_CUTOFF", nfl_joint_count=None)
    result = build_personnel(day, inputs, stage, card)
    from .personnel_stage import run_stage
    try:
        result.update(run_stage(day, inputs, stage, path, card))
    except ERRORS as exc:
        result.update(nfl_starter_error=f"{type(exc).__name__}: {exc}", nfl_starter_count=None)
    try:
        result.update(build_joint_stage(day, inputs, stage, card))
    except ERRORS as exc:
        result.update(nfl_joint_error=f"{type(exc).__name__}: {exc}", nfl_joint_count=None)
    return result


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def personnel_gate(event, teams):
    """A contradicted assignment cannot support a new contract."""
    linked = event["teams"]
    require(set(linked) == set(teams) and len(linked) == 2, "NFL_QB_TEAM_LINK")
    for row in linked.values():
        require(row["qb_linked"] is True and row["qb_name"], "NFL_QB_LINK")
        require(row["scheduled_qb_inactive"] is not True and row["scheduled_qb_out"] is not True,
                "NFL_SCHEDULED_QB_UNAVAILABLE")
        require(row["scheduled_qb_out"] is False and not row["inactive_qb_unresolved"],
                "NFL_QB_OUT_UNRESOLVED")
    require(event["weekly_verified"] is True, "NFL_WEEKLY_UNVERIFIED")


def verify_markets(markets):
    require(set(markets) == {"moneyline","margin","total"}, "JOINT_INCOMPLETE")
    for kind, pair in markets.items():
        sides = ("OVER","UNDER") if kind == "total" else ("HOME","AWAY")
        require(set(pair) == set(sides), "JOINT_SIDES")
        a,b = (pair[k] for k in sides)
        if kind == "moneyline":
            require(a["line"] is b["line"] is None, "ML_LINE")
        else:
            require(all(type(x["line"]) in (int,float) and x["line"] % .5 == 0 for x in (a,b))
                    and a["line"] == (b["line"] if kind=="total" else -b["line"]), "LINE_PAIR")
        for x in (a,b):
            p = [x[k] for k in ("win","push","loss")]
            require(all(type(v) in (int,float) and 0 <= v <= 1 for v in p)
                    and abs(sum(p)-1) < 1e-10, "JOINT_MASS")
            if x["line"] is not None and x["line"] % 1:
                require(x["push"] == 0, "HALF_PUSH")
        require(all(abs(a[k]-b[v]) < 1e-10 for k,v in
                    (("win","loss"),("push","push"),("loss","win"))), "JOINT_OPPOSITES")


def nfl_readback(inputs, coverage):
    from scripts.research_coverage_readback import digest, member, read, stamp
    from .nfl_joint import MODEL, POOL_SHA
    day = coverage["date"]
    stage = coverage["stages"]["nfl"]
    require(stage.get("winner_rows_readback") is not None, "NATIVE_EVIDENCE_UNVERIFIED")
    run, attempt = coverage["source_run_id"], coverage["source_run_attempt"]
    root = inputs / f"evidence-nfl-{day}-{run}-{attempt}"
    require(digest(root/"stage_manifest.json")==stage["manifest_sha256"], "STAGE_CHANGED")
    manifest = read(root/"stage_manifest.json")
    receipt = read(member(root,"stage_receipt.json",manifest))
    def bound(key):
        p = member(root,receipt[key+"_path"],manifest)
        require(digest(p)==receipt[key+"_sha256"], "SUPPLEMENT_HASH")
        v = read(p)
        require(v["date"]==day and v["action_authority"] is False and v["official_units"]==0,
                "SUPPLEMENT_AUTHORITY")
        return v
    personnel = bound("nfl_personnel")
    joint = bound("nfl_joint")
    card = read(member(root,receipt["card"],manifest))
    rows = {r["event_id"]:r for r in card["forecasts"]}
    require(personnel["schema"]=="sports.nfl.personnel_evidence.v1"
            and personnel["selected_qb_arm_injury_input_consumed"] is False
            and personnel["events"].keys()==rows.keys(), "PERSONNEL_SCOPE")
    require(joint["schema"]=="nfl.same_arm_shadow.v1" and joint["model_id"]==MODEL
            and joint["native_card_sha256"]==receipt["card_sha256"]
            and joint["personnel_sha256"]==receipt["nfl_personnel_sha256"]
            and joint["pool_sha256"]==POOL_SHA and joint["registration_eligible"] is False
            and joint["publication_eligible"] is False and joint["market_overlay"] is False
            and joint["cutoff_utc"]==personnel["cutoff_utc"]==card["as_of_utc"], "JOINT_BINDING")
    games = read(member(root,"schedule.json",manifest))["games"]
    require(set(joint["events"])=={g["event_id"] for g in games} and len(games)==len(joint["events"])
            and rows.keys() <= joint["events"].keys(), "JOINT_CENSUS")
    conflicts, available, weekly = [], [], 0
    for key,p in personnel["events"].items():
        require(p["status"]=="HOLD" and p["qb_confirmed"] is False, "PERSONNEL_CLEARANCE")
        weekly += int(p["weekly_verified"] is True)
        if any(t["scheduled_qb_out"] or t["scheduled_qb_inactive"] for t in p["teams"].values()):
            conflicts.append(key)
    for key,j in joint["events"].items():
        require(j["event_id"]==key and j["status"]=="HOLD" and j["action_authority"] is False
                and j["qualification"]=="NO_PICK" and j["model_id"]==MODEL, "JOINT_AUTHORITY")
        if j["diagnostic_status"]=="HOLD":
            require(not j["markets"], "HELD_MARKETS")
            continue
        row = rows[key]
        personnel_gate(personnel["events"][key], (row["away_team"],row["home_team"]))
        require(j["diagnostic_status"]=="AVAILABLE" and key in receipt["verified_event_ids"]
                and stamp(card["generated_at_utc"])<=stamp(j["computed_utc"])<stamp(row["start_time_utc"])
                and stamp(j["computed_utc"])<=stamp(receipt["finished_at_utc"]), "JOINT_CLOCK")
        verify_markets(j["markets"])
        available.append(key)
    require(len(available)==receipt["nfl_joint_count"] and weekly==receipt["nfl_weekly_verified"]
            and len(joint["events"])-len(available)==receipt["nfl_joint_hold_count"]
            and receipt["nfl_personnel_holds"]==len(rows), "COUNT_DISAGREEMENT")
    starters = None
    if "nfl_starter_path" in receipt:
        from .personnel_stage import verify
        starters = bound("nfl_starter")
        verify(starters, card, receipt)
    from .live_personnel_readback import verify_next
    live = verify_next(inputs, root, coverage, card, receipt, starters, games)
    return dict(starter_readback=live, starter_shadow=starters, joint_rows=len(available), weekly_verified=weekly, personnel_holds=len(rows),
                qb_conflicts=conflicts, personnel=personnel, joint=joint)


def retain_forward(root, output):
    """Bind forward counts to a persisted, reread diagnostic population."""
    from . import forward_qualification, event_ledger
    rows = []
    report = forward_qualification.report(root, diagnostic_rows=rows)
    if report["errors"]:
        return report, dict(status="INVALID_LEDGER", rows=None)
    if not rows:
        return report, dict(status="NO_VERIFIED_FORWARD_DECISIONS", rows=0)
    path = output/"forward-decisions.jsonl"
    try:
        require(len(rows) == report["diagnostic_n_picks"], "FORWARD_CENSUS")
        records = [event_ledger.make_record(row, row.get("quarantine_gap")) for row in rows]
        require(all((record["disposition"]=="QUARANTINE_12PP") ==
                    (row["disposition"]=="QUARANTINE_12PP")
                    for row,record in zip(rows,records,strict=True)), "GAP_BAND_CONFLICT")
        receipt = event_ledger.write_ledger(path, records)
        missing = sum(r["scale_status"]=="MISSING_NATIVE_BRIDGE" for r in records)
        return report, dict(receipt, path=path.name, status="PAIRED_READBACK",
                            missing_native_bridge=missing, qualification_authority=False)
    except ERRORS as exc:
        failure = dict(status="INVALID_EVENT_READBACK", errors=[str(exc)], **{
            k:report[k] for k in ("action_authority","publication_eligible","market_overlay",
                                 "official_units","selection")})
        return failure, dict(status="INVALID_EVENT_READBACK", rows=None)


def retain_diagnostics(inputs, output, coverage):
    from scripts.research_coverage_readback import digest
    report = dict(RESEARCH, schema="sports.accuracy_readback.v2",
                  **{k:coverage[k] for k in ("date","source_run_id","source_run_attempt","source_code_sha")})
    try:
        report["nfl"] = nfl_readback(inputs, coverage)
    except ERRORS as exc:
        report["nfl"] = dict(status="HOLD",reason=f"{type(exc).__name__}: {exc}")
    from .live_personnel_readback import TARGETS
    report["dec20_personnel_ledger"] = TARGETS
    live = report["nfl"].get("starter_readback", dict(status="HOLD", verified=None,
        reason=report["nfl"].get("reason", "NO_NFL_EVIDENCE")))
    report["starter_consumption"] = live
    report["empirical"] = empirical.report()
    report["selection"] = ledger_screen(ROOT/"data/grading/canonical")
    report["forward_qualification"], report["forward_events"] = retain_forward(
        ROOT/"data/grading/canonical", output)
    # Archive has a separate namespace and is never input to the forward reader.
    import os
    if os.getenv("GITHUB_ACTIONS") == "true" and "stages" in coverage:
        from .event_ledger import export_history
        archive = output/"nfl-ml-discovery.jsonl"
        try:
            report["historical_events"] = dict(export_history(archive), path=archive.name,
                                               status="ARCHIVE_READBACK")
        except (*ERRORS, RuntimeError, ImportError) as exc:
            report["historical_events"] = dict(status="HOLD", reason=str(exc), rows=None)
    path = output/"accuracy-v2.json"
    with path.open("x") as f:
        json.dump(report,f,sort_keys=True,allow_nan=False,indent=2)
    return dict(RESEARCH, path=path.name, sha256=digest(path), starter_consumption=live,
                calibration=report["empirical"]["status"], selection=report["selection"]["reason"],
                **{k:report["nfl"].get(k) for k in ("joint_rows","weekly_verified","personnel_holds","qb_conflicts")})
