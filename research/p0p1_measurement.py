"""P0/P1 candidate validation. Pure functions; no dispatch, fitting or release."""
from datetime import datetime, timezone
from math import isfinite
import re
from collections import defaultdict
from collections.abc import Mapping
from zoneinfo import ZoneInfo

def need(ok,reason):
    if not ok: raise ValueError(reason)
def time(s):
    x=datetime.fromisoformat(s.replace("Z","+00:00"))
    need(x.tzinfo is not None,"NAIVE_TIME");return x.astimezone(timezone.utc)
def hash_ok(s):return isinstance(s,str) and re.fullmatch("[a-f0-9]{64}",s) is not None

def recovery_intent(day,asof,deadline,next_start,*,missing_verified,active_run,consumed_keys,owner_authorized):
    """Decision receipt only. A watchdog must separately verify artifacts and execute.
    No new timer/dispatch; a late historical run is never made prospective."""
    key="daily-delivery/"+day
    state="HOLD"
    if owner_authorized is True and missing_verified is True and active_run is False and key not in consumed_keys:
        if time(deadline)<=time(asof)<time(next_start):state="ELIGIBLE_INTENT_ONLY"
    return {"incident_key":key,"state":state,"dispatch_performed":False,"action_authority":False}

def archival_candidate(job,proof):
    """A missing legacy artifact cannot be marked complete. Approval/dependencies need independent proof."""
    missing=job["units_total"]-job["units_done"]
    need(missing>0 and job["status"]!="COMPLETE","RECOVERY_ACCOUNTING")
    checks={"owner_decision":hash_ok(proof.get("owner_decision_sha256")),
            "backup_scope":hash_ok(proof.get("backup_search_manifest_sha256")),
            "dependency_isolation":hash_ok(proof.get("dependency_audit_sha256")),
            "negative_controls":hash_ok(proof.get("negative_tests_receipt_sha256"))}
    return {"job_id":job["job_id"],"units_done":job["units_done"],"units_total":job["units_total"],
            "missing_units":missing,"original_deadline":job["deadline_utc"],"original_status":job["status"],
            "candidate_status":"PROOF_REVIEW_REQUIRED" if all(checks.values()) else "BLOCKED_EXTERNAL_EVIDENCE",
            "checks":checks,"health_override":False,"terminal_closure":False}

_SETTLEMENT = "FULL_GAME_INCLUDING_OVERTIME"
_CANDIDATE = "STRUCTURALLY_VERIFIED_CANDIDATE_NOT_ENROLLED"
_EVENT_KEYS = ("event_id", "home_id", "away_id", "start", "settlement")


def _number(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def _line(value):
    return _number(value) and value != 0 and value % 0.5 == 0


def _verified(record, receipts):
    """Compare a flat projection to the upstream verifier's independent snapshot."""
    digest = record.get("receipt_sha256")
    if not hash_ok(digest) or not isinstance(receipts, Mapping):
        return False
    original = receipts.get(digest)
    # Ordinary dict equality permits True in place of 1.
    return (isinstance(original, Mapping) and original.keys() == record.keys()
            and all(type(original[k]) is type(v) and original[k] == v for k, v in record.items()))


def _event(record):
    return tuple(record.get(k) for k in _EVENT_KEYS)


def paired_contract(candidate, verified_digests):
    """Offline only. Input digests map to independently verified normalized rows.
    The candidate cutoff is when the two directions are compared to the quote.
    This function neither authenticates source bytes nor enrolls a candidate.
    """
    event = _event(candidate)
    need(candidate["league"] == "CBB" and all(isinstance(v, str) and v.strip() == v and v for v in event)
         and event[0].startswith("CBB:") and event[0][4:].strip() and event[1] != event[2]
         and event[-1] == _SETTLEMENT, "EVENT_SCOPE")
    start, cut = time(candidate["start"]), time(candidate["cutoff"])
    need(type(candidate["neutral"]) is bool and
         candidate["date"] == start.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat(),
         "SLATE_IDENTITY")
    q, n, p = candidate["quote"], candidate["native"], candidate["pace"]
    for record in (q, n, p):
        need(_verified(record, verified_digests), "UNVERIFIED_RECEIPT")
        need(_event(record) == event, "EVENT_IDENTITY")
    need(len({r["receipt_sha256"] for r in (q, n, p)}) == 3, "DISTINCT_RECEIPTS")
    retrieved = time(q["retrieved"])
    need(q["quote_time_verified"] is True and time(q["observed"]) <= retrieved <= cut < start,
         "QUOTE_CLOCK")
    line = q["home_line"]
    need(_line(line) and _line(q["away_line"]) and line == -q["away_line"], "QUOTE_SIGN")
    for role, parent in (("native", n), ("pace", p)):
        model = parent.get("model_id")
        need(parent.get("arm") == role and isinstance(model, str) and model and model.strip() == model
             and hash_ok(parent.get("fit_sha256")) and _number(parent.get("home_margin")), "PARENT_FIT")
        cutoff, writer = time(parent["cutoff"]), time(parent["writer"])
        need(cutoff <= writer <= cut, "PARENT_CLOCK")
        if role == "native" and parent.get("market_blind") is True:
            need(parent.get("quote_sha256") is None, "BLIND_QUOTE_CONFLICT")
        else:
            need(parent.get("market_blind", False) is False and parent.get("quote_sha256") == q["receipt_sha256"]
                 and retrieved <= cutoff, "PARENT_QUOTE_OR_CLOCK")
    need(n["model_id"] != p["model_id"], "DISTINCT_ARM_ID")

    def direction(parent):
        delta = parent["home_margin"] + line
        need(_number(delta), "MARGIN_OVERFLOW")
        return int(delta > 0) - int(delta < 0)

    return {**dict(zip(_EVENT_KEYS, event)), "date": candidate["date"], "cutoff": candidate["cutoff"],
            "quote_sha256": q["receipt_sha256"], "native_sha256": n["receipt_sha256"],
            "pace_sha256": p["receipt_sha256"], "home_line": line,
            "native_side": direction(n), "pace_side": direction(p), "designated_home_side": 1,
            "underdog_side": 1 if line > 0 else -1, "neutral": candidate["neutral"],
            "status": _CANDIDATE, "official_units": 0}


def paired_metrics(rows, verified_digests=None):
    """Count only matched, decisive synthetic pairs. No enrollment or official grading.

    Each row is a frozen candidate with its own receipt_sha256 and a separate
    result record. The verifier supplies both normalized records by digest.
    """
    seen = set()
    counts = defaultdict(lambda: {"n": 0, "native": 0, "pace": 0, "home": 0, "underdog": 0})
    for row in rows:
        result = row.get("result")
        pair = {k: v for k, v in row.items() if k != "result"}
        if (not isinstance(result, Mapping) or not _verified(pair, verified_digests)
                or not _verified(result, verified_digests) or _event(result) != _event(pair)
                or pair.get("status") != _CANDIDATE or pair.get("settlement") != _SETTLEMENT
                or result.get("status") != "FINAL" or result.get("void") is not False):
            continue
        margin, line = result.get("actual_home_margin"), pair.get("home_line")
        if (type(margin) is not int or not _number(margin) or margin == 0 or not _line(line)
                or type(pair.get("neutral")) is not bool
                or any(type(pair.get(k)) is not int or pair[k] not in (-1, 1)
                       for k in ("native_side", "pace_side", "designated_home_side", "underdog_side"))
                or pair["designated_home_side"] != 1 or pair["underdog_side"] != (1 if line > 0 else -1)):
            continue
        need(pair["event_id"] not in seen, "DUPLICATE_EVENT")
        seen.add(pair["event_id"])
        delta = margin + line
        if not _number(delta) or delta == 0:
            continue
        actual = 1 if delta > 0 else -1
        keys = ("all", "disagree" if pair["native_side"] != pair["pace_side"] else "agree",
                "neutral" if pair["neutral"] else "non_neutral", "day:" + pair["date"])
        for k in keys:
            x = counts[k]
            x["n"] += 1
            x["native"] += pair["native_side"] == actual
            x["pace"] += pair["pace_side"] == actual
            x["home"] += actual == 1
            x["underdog"] += actual == pair["underdog_side"]
    return dict(counts)


def scoring_opportunity_accounting(possessions,turnovers,inclusive_oreb,points):
    for x in (possessions,turnovers,inclusive_oreb,points):
        need(type(x) in (int,float) and isfinite(x) and x>=0,"ACCOUNTING_DOMAIN")
    need(turnovers<=possessions,"TURNOVER_DENOMINATOR")
    opportunities=possessions-turnovers+inclusive_oreb;need(opportunities>0,"NO_OPPORTUNITIES")
    return {"opportunities":opportunities,"points_per_opportunity":points/opportunities,
            "denominator":"POSSESSIONS_MINUS_TURNOVERS_PLUS_INCLUSIVE_OREB","prediction":False}

def incremental_feature_contract(features,cutoff):
    """Forbid reapplying raw Four Factors as multipliers to a fitted ORtg prediction."""
    need(features["method"] in ("JOINT_FITTED_FEATURES","OUT_OF_SAMPLE_INCREMENTAL_RESIDUAL"),"DOUBLE_COUNTING_UNVALIDATED")
    need(features["denominator"]=="COMMON_POSSESSION_AND_OPPORTUNITY_ACCOUNTING","DENOMINATOR_MISMATCH")
    for r in features["inputs"]:
        need(hash_ok(r["source_sha256"]) and time(r["available_at"])<=time(r["retrieved_at"])<=time(cutoff),"FEATURE_CLOCK")
    return "SPECIFICATION_ONLY_NO_FIT"

def rotation_branch(league,n_ot,minutes,out_ids):
    need(league in {"nba","wnba","cbb"} and type(n_ot) is int and n_ot>=0,"ROTATION_SCOPE")
    duration=(48 if league=="nba" else 40)+5*n_ot
    need(all(type(x) in (int,float) and isfinite(x) and 0<=x<=duration for x in minutes.values()),"INDIVIDUAL_MINUTE_BUDGET")
    need(all(minutes.get(p,0)==0 for p in out_ids),"OUT_PLAYER_MINUTES")
    need(abs(sum(minutes.values())-5*duration)<1e-8,"TEAM_MINUTE_BUDGET")
    return {"team_minutes":5*duration,"overtime_periods":n_ot,"status":"CONSERVATION_ONLY"}
