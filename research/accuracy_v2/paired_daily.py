"""Invoke inside register-current only, after the independent native writer.

Authorizations are predeclared exact event contracts reviewed with source terms.
An empty scope never calls any provider. No legacy or historical receipt is edited.
"""
import json
import os
from pathlib import Path
import subprocess
from . import paired_registration as writer, paired_feed as feed
from .candidate import encode
from .select_pick import instant

# Frozen templates contain every field except day/run/attempt/sha/frozen_at/forecast_sha256.
# No discovery of lines or selection of the larger edge after looking at prices.
AUTHORIZED = ()


def _bind(inputs,template,context):
    from .native_contract import load_verified, _hash
    from .paired_registration import _require
    track = template["league"]
    stage = load_verified(inputs,track,context["date"],context["run_id"],
                          context["run_attempt"],context["source_sha"])
    event = template["event_id"]
    row = stage["rows"][event]
    _require(event in stage["receipt"]["verified_event_ids"] and
             row["forecast_status"]=="FORECAST_GENERATED" and
             (row["home_team"],row["away_team"])==(template["home"],template["away"]) and
             instant(row["start_time_utc"])==instant(template["event_start"]),"UNBOUND_PARENT")
    now = writer._now()
    return dict(template,day=context["date"],run=context["run_id"],attempt=context["run_attempt"],
                sha=context["source_sha"],forecast_sha256=_hash(row),frozen_at=now)


def run(root,inputs,context,group):
    writer._require(group in ("shared","cbb"),"REGISTRATION_GROUP")
    rows = []
    for spec in AUTHORIZED:
        if spec["date"]!=context["date"] or (spec["contract"]["league"]=="CBB")!=(group=="cbb"):
            continue
        template = spec["contract"]
        item = dict(event=template["event_id"],product=template["product"],status="HOLD")
        rows.append(item)
        try:
            plan = _bind(inputs,template,context)
            pin = writer._digest(encode(plan))
            digest = writer.register(root,inputs,plan,pin)
            folder = root/writer.DIRECTORY/writer.key(plan)
            r,_ = writer.replay(root,folder,digest)
            item.update(status="LOCAL_RECEIPT",key=folder.name,receipt_sha256=digest,
                        plan_sha256=pin,candidate="research_selection" in r,
                        deadline=min(plan["cutoff"],r["quote"]["expires_at"],key=instant))
        except (ValueError,TypeError,KeyError,OSError,ArithmeticError,RuntimeError) as exc:
            item["reason"] = type(exc).__name__
            if isinstance(exc,ValueError) and str(exc).replace("_","").isalnum() and str(exc).isupper():
                item["reason"] = str(exc)
    return dict(**writer.OFF,rows=rows,operator_scopes=len(feed.SOURCES),
                status="NO_AUTHORIZED_PLANS" if not rows else
                ("HOLD" if any(r["status"]=="HOLD" for r in rows) else "PENDING_REMOTE_READBACK"))


if __name__=="__main__":
    from scripts.register_daily_card import runtime_context
    context = runtime_context(os.environ["DATE"],os.environ["GITHUB_SHA"],env=os.environ,
        event=json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()),
        checkout_sha=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip())
    result = run(Path("registry/data/grading/canonical"),Path("registration-inputs"),
                 context,os.environ["REGISTRATION_GROUP"])
    with Path("registration/paired.json").open("xb") as f:
        f.write(encode(result))
    print("PAIRED_REGISTRATION",result["status"],len(result["rows"]))
    raise SystemExit(int(result["status"]=="HOLD"))
