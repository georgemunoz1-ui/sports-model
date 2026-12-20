"""Frozen seven uncertified contracts. The ESPN close key denotes a snapshot only."""
from hashlib import sha256
import json
import math

from .graded import _receipt
from .select_pick import devig_power, instant


PINS = {
    "055ccb4c639bf7fc4b870cb14c5a261f4ecd68090519e6f79f453a95fa12df79",
    "aa8da6e06c25eeb5bd4d7d4f798a338806f3a7c90aabfd414bf0fc2ea6e297f4",
    "f5dcdb1022fad210fee8affba5c0dddff3d3d5aac815f0d68a0f6bf858fbe94a",
    "e2d4940e9b9b7ffe91ef61dd80b94656b9460327273c00dc9c7d141de3dd44e1",
    "d65423a0aa572863d351d96c97eb3f831956741dfcdeb1eb465a3d90c44daa4d",
    "86261f66894a6b4e146f75a02fdd75a3f66944db2958294d25583f59d3010a53",
    "fc0f6c77c8b60895e258f983c1bb5925bf59db3d785128bd7f274b1c7343066d",
}


def _pair(event, q):
    if event["date"] != q["event_start"]:
        raise ValueError("SNAPSHOT_START")
    book, = [r for r in event["competitions"][0]["odds"] if r["provider"]["name"] == q["provider"]]
    market = q["product"]
    pair = book[{"margin":"pointSpread", "total":"total", "moneyline":"moneyline"}[market]]
    side = q["side"].lower()
    other = {"home":"away","away":"home","under":"over","over":"under"}[side]
    f, b = pair[side]["close"], pair[other]["close"]
    odds = [int(r["odds"]) for r in (f,b)]
    if odds[0] != q["american_odds"] or any(abs(x)<100 for x in odds):
        raise ValueError("PRICE")
    line = q["line"]
    if market == "margin" and (float(f["line"]) != line or float(b["line"]) != -line):
        raise ValueError("ATS_LINE")
    if market == "total" and any(r["line"] != s[0]+str(line) for r,s in ((f,side),(b,other))):
        raise ValueError("TOTAL_LINE")
    if market == "moneyline" and line is not None:
        raise ValueError("ML_LINE")
    return devig_power([1+(p/100 if p>0 else -100/p) for p in odds])[0]


def report(root):
    market = root/"market_products"
    nfl = root/"nfl_products"
    candidates = [(False, x) for x in (market/"grades.jsonl").read_bytes().splitlines()]
    candidates.extend((True,p.read_bytes()) for p in sorted((nfl/"grades").glob("*.json")))
    rows, pins = [], set()
    for football, raw in candidates:
        pin = sha256(raw).hexdigest()
        if pin not in PINS:
            continue
        pins.add(pin)
        grade = json.loads(raw)
        receipt, issued = _receipt(root, grade, football)
        q = receipt["quote"]
        if not (receipt["certified_calibration_eligible"] is False and q["clock_basis"]=="RETRIEVAL_ONLY"
                and instant(q["retrieved"]) <= instant(issued) < instant(q["event_start"])):
            raise ValueError("EXCLUSION_IDENTITY")
        key = q["source_sha256"]
        file = nfl/"sources"/key if football else market/"sources"/(key+".json")
        blob = file.read_bytes()
        if sha256(blob).hexdigest() != key:
            raise ValueError("UNBOUND_SNAPSHOT")
        eid = q["provider_event_id"] if football else receipt["event_id"].split(":")[1]
        event, = [r for r in json.loads(blob)["events"] if r["id"] == eid]
        ref = _pair(event,q)
        mass = receipt["probabilities"]
        model = mass["win"]/(mass["win"]+mass["loss"])
        outcome = (grade["settled"] if football else grade)["outcome"].upper()
        y = {"WIN":1,"LOSS":0}[outcome]
        loss = grade["settled"]["decisive_brier"] if football else grade["brier_decisive"]
        if not math.isclose(loss,(model-y)**2,abs_tol=1e-10):
            raise ValueError("EXCLUDED_BRIER")
        rows.append(dict(event_id=receipt["event_id"],product=q["product"],side=q["side"],line=q["line"],
                         retrieved=q["retrieved"],model=model,proxy=ref,gap_pp=100*(model-ref),
                         outcome=y,grade_sha256=pin))
    if pins != PINS or len(rows) != len(PINS):
        raise ValueError("FROZEN_EXCLUSION_CENSUS")
    rows.sort(key=lambda r: abs(r["gap_pp"]),reverse=True)
    return dict(rows=rows,events=len({r["event_id"] for r in rows}),
                event_products=len({(r["event_id"],r["product"]) for r in rows}),
                abs_gap_ge_12pp=sum(abs(r["gap_pp"]) >= 12 for r in rows),
                bias="UNIDENTIFIABLE_NO_ADMITTED_COMPARATOR", eligible=0,
                benchmark="POWER_DEVIG_RETRIEVAL_ONLY", action_authority=False, official_units=0)
