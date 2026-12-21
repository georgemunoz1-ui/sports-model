"""Independent research writer. Only precommitted plans with reviewed terms may run.

The canonical writer must hold its existing single-writer lock. Each complete
directory is installed once. An interrupted capture is never silently repriced.
Pre-game readback is separate from binary grade validation and qualification.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from . import candidate as c, paired_feed as feed
from .empirical import TRACKS
from .select_pick import instant

PT = ZoneInfo("America/Los_Angeles")
OFF = dict(action_authority=False, official_units=0, market_overlay=False,
           publication_eligible=False, selection="NO_PICK")
DIRECTORY = "paired_products"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(data):
    return sha256(data).hexdigest()


def _require(ok, code):
    if not ok:
        raise ValueError(code)


def key(plan):
    # No extra decisions for switching sides, operators, snapshots or lines.
    return _digest(c.encode([plan[k] for k in (
        "league","event_id","model_id","model_version","product","settlement")]))


def _native(inputs, plan, quote):
    from .native_contract import verify
    return verify(inputs,plan,quote)


def _contract(plan, pin, feed_pin, quote, probs, stamp):
    _require(instant(stamp).astimezone(PT).date().isoformat() >= c.START,"BEFORE_COHORT")
    _require(set(probs)=={"win","push","loss"} and
             all(type(v) in (float,int) and 0 <= v <= 1 for v in probs.values())
             and abs(sum(probs.values())-1)<1e-10 and probs["push"] < 1
             and (quote["line"] is None or not quote["line"]%1 or probs["push"]==0),
             "INVALID_DECISION_MASS")
    record = dict(schema="research.paired.v1",league=plan["league"],event_id=plan["event_id"],
                  model_id=plan["model_id"],model_version=plan["model_version"],
                  home_team=plan["home"],away_team=plan["away"],start_time_utc=plan["event_start"],
                  forecast_sha256=plan["forecast_sha256"],plan_sha256=pin,feed_sha256=feed_pin,
                  probabilities=probs,quote=quote,certified_calibration_eligible=True,
                  sportsbook_terms_verified=True,**OFF)
    return c.freeze(record,stamp,plan["model_version"])


def replay(root, folder, expected=None):
    raw = (folder/"receipt.json").read_bytes()
    digest = _digest(raw)
    _require(expected is None or digest==expected,"WRITER_DIGEST")
    body = json.loads(raw)
    plan,stamp = body["plan"],body["registered_at_utc"]
    pin = _digest(c.encode(plan))
    _require(folder.name==key(plan),"WRITER_KEY")
    contract = body["contract"]
    feed_pin = contract["feed_sha256"]
    q = feed.readback(root,plan,pin,plan["source_id"],feed_pin,stamp)
    rebuilt = _contract(plan,pin,feed_pin,q,contract["probabilities"],stamp)
    _require(raw==c.encode(dict(contract=rebuilt,plan=plan,registered_at_utc=stamp)),"WRITER_BINDING")
    entry = folder/c.LEDGER
    if "research_selection" in rebuilt:
        _require(entry.read_bytes()==c.encode(c.entry(rebuilt,digest))+b"\n","DECISION_BINDING")
    else:
        _require(not entry.exists(),"UNEXPECTED_SELECTION")
    return rebuilt,digest


def register(root, inputs, plan, pin):
    """Use only inside a validated registration job. Production supplies its own clock."""
    _require(_digest(c.encode(plan))==pin,"PLAN_BINDING")
    _require(instant(_now()).astimezone(PT).date().isoformat() >= c.START,"BEFORE_COHORT")
    parent = root/DIRECTORY
    target = parent/key(plan)
    if target.exists():
        contract,digest = replay(root,target)
        _require(contract["plan_sha256"]==pin,"FIRST_ISSUE_CONFLICT")
        return digest
    args = root,plan,pin,plan["source_id"]
    feed_pin = feed.acquire(*args)
    quote = feed.readback(*args,feed_pin,_now())
    probs = _native(inputs,plan,quote)
    parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)/target.name
        folder.mkdir()
        stamp = _now()
        quote = feed.readback(*args,feed_pin,stamp)
        contract = _contract(plan,pin,feed_pin,quote,probs,stamp)
        raw = c.encode(dict(contract=contract,plan=plan,registered_at_utc=stamp))
        with (folder/"receipt.json").open("xb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        digest = _digest(raw)
        if "research_selection" in contract:
            c.persist(folder,contract,digest)
        replay(root,folder,digest)
        final = _now()
        _require(instant(final)>=instant(stamp),"CLOCK_REVERSED")
        feed.readback(*args,feed_pin,final)
        folder.rename(target)
    replay(root,target,digest)
    return digest


def inventory(root):
    """Enumerate every track/market, including those without a reviewed operator."""
    cells = {t:{m:dict(registered=0,candidates=0,reviewed_sources=0)
                for m in feed.MARKETS.values()} for t in TRACKS}
    for _,track,kind,_ in feed.SOURCES:
        cells[track][feed.MARKETS[kind]]["reviewed_sources"] += 1
    parent = root/DIRECTORY
    ids = set()
    if parent.exists():
        for folder in sorted(parent.iterdir()):
            r,digest = replay(root,folder)
            _require(digest not in ids,"DUPLICATE_RECEIPT")
            ids.add(digest)
            cell = cells[r["league"]][feed.MARKETS[r["quote"]["product"]]]
            cell["registered"] += 1
            cell["candidates"] += int("research_selection" in r)
    return dict(tracks=cells,rule=c.RULE,registered=len(ids),
                candidates=sum(x["candidates"] for row in cells.values() for x in row.values()),
                qualification_authority=False,**OFF)


if __name__ == "__main__":
    from .empirical import ROOT
    print(json.dumps(inventory(ROOT/"data/grading/canonical"),sort_keys=True,allow_nan=False))
