"""Prospective research only. No lambda, ROI, approval or live selection inputs."""
from decimal import Decimal
from hashlib import sha256
import json
import os
import re
from zoneinfo import ZoneInfo

from .select_pick import devig_power, instant, valid_line

START = "2026-12-21"
RULE = "QUAL_CANDIDATE.PT20261221.raw_power.4_to_lt12.v1"
CLASS = "QUAL_CANDIDATE"
LEDGER = "qualification_ledger.jsonl"


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def gap(p, q):
    return abs(Decimal(str(p)) - Decimal(str(q))).quantize(Decimal("0.00000000000001"))


def freeze(contract, decision_at_utc, model_version):
    """Called on a new contract by the registry writer, before serialization."""
    c = contract
    if (c.get("certified_calibration_eligible") is not True
            or c.get("sportsbook_terms_verified") is not True
            or c.get("action_authority") is not False or c.get("official_units") != 0
            or any(k in c for k in ("research_selection","outcome","settled","decision_class","disposition"))
            or c.get("blocking_reasons") or c.get("quarantined") or c.get("fit_quarantine")
            or c.get("status","FRESH") != "FRESH"
            or not isinstance(model_version,str) or not model_version.strip()
            or model_version.strip() != model_version or c.get("model_version",model_version) != model_version):
        return c
    model = c.get("model_id") or c.get("source",{}).get("procedure")
    if not isinstance(model,str) or not model.strip():
        return c
    versions = [token for token in model.split(".") if re.fullmatch("v[0-9]+",token)]
    if versions and versions != [model_version]:
        return c
    q = c["quote"]
    stamp = instant(decision_at_utc)
    market = {"moneyline":"ML","margin":"ATS","total":"TOTAL"}[q["product"]]
    if (stamp.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() < START
            or not q.get("clock_basis") or q["clock_basis"] == "RETRIEVAL_ONLY"
            or q.get("executable") is not True or not q.get("observed") or not q.get("expires_at")
            or not instant(q["observed"]) <= instant(q["retrieved"]) <= stamp
            < min(instant(q["expires_at"]), instant(c["start_time_utc"]))
            or instant(q["event_start"]) != instant(c["start_time_utc"])
            or not valid_line(market,q["line"]) or not q.get("settlement")
            or q["side"].lower() not in (("under","over") if market=="TOTAL" else ("home","away"))
            or any(q[k] != c[k+"_team"] for k in ("away","home"))
            or not re.fullmatch("[a-f0-9]{64}",q["source_sha256"])):
        return c
    odds = q.get("american_odds"), q.get("opposite_american_odds")
    mass = c["probabilities"]
    if (not all(type(x) is int and abs(x)>=100 for x in odds)
            or not all(type(mass[k]) in (int,float) and 0<=mass[k]<1 for k in ("win","loss","push"))
            or min(mass["win"],mass["loss"])<=0
            or abs(sum(mass[k] for k in ("win","loss","push"))-1)>1e-10
            or (q["line"] is not None and q["line"]%1 and mass["push"])):
        return c
    fair = .5 if odds[0]==odds[1] else devig_power([1+(x/100 if x>0 else -100/x) for x in odds])[0]
    raw = mass["win"]/(mass["win"]+mass["loss"])
    if not Decimal(".04") <= gap(raw,fair) < Decimal(".12"):
        return c
    link = dict(rule=RULE, disposition=CLASS, decision_at_utc=decision_at_utc,
                model_version=model_version, model_prob=raw, fair_prob=fair,
                action_authority=False, official_units=0)
    link["decision_id"] = sha256(encode([c,link])).hexdigest()
    return dict(c,research_selection=link)


def entry(c, digest):
    link = c["research_selection"]
    bare = {k:v for k,v in c.items() if k!="research_selection"}
    if (not re.fullmatch("[a-f0-9]{64}",digest) or
            encode(freeze(bare,link["decision_at_utc"],link["model_version"])) != encode(c)):
        raise ValueError("INVALID_CANDIDATE")
    return dict(link, event_id=c["event_id"], receipt_sha256=digest, decision_class=CLASS)


def persist(root, contract, receipt_sha256):
    """Caller owns canonical registry lock. Identical retries never add observations."""
    target = root/LEDGER
    item = entry(contract,receipt_sha256)
    if target.exists():
        for line in target.read_bytes().splitlines():
            old = json.loads(line)
            if any(old[k]==item[k] for k in ("decision_id","receipt_sha256")):
                if encode(old)!=encode(item):
                    raise ValueError("QUALIFICATION_CONFLICT")
                return
    with target.open("ab") as f:
        f.write(encode(item)+b"\n")
        f.flush()
        os.fsync(f.fileno())
