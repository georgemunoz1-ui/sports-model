"""Reprice an exact new contract from independently verified ordinary hosted evidence.

No fallback previews, quote-conditioned model fitting, inferred missing laws, or
promotion of old receipts. This module verifies the model side only. Its caller
must separately authenticate the operator, pair, clocks, registration and final.
"""
from datetime import date
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from .select_pick import instant, valid_line


def _need(ok, error):
    if not ok:
        raise ValueError(error)


def _hash(row):
    return sha256(json.dumps(row,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _location(inputs, track, day, run, attempt, sha, pins):
    _need(track in ("NBA","NHL","CBB","NFL","CFB-FBS","CFB-FCS","WNBA","MLB","MLS"), "UNKNOWN_TRACK")
    _need(track != "CFB-FCS", "FCS_PARENT_NOT_ENROLLED")
    _need(date.fromisoformat(day).isoformat() == day and re.fullmatch("[0-9a-f]{40}",sha)
          and all(re.fullmatch("[1-9][0-9]*",str(v)) for v in (run,attempt)), "NATIVE_IDENTITY")
    if pins is None:
        _need(os.getenv("GITHUB_ACTIONS")=="true" and
              os.getenv("GITHUB_REPOSITORY")=="georgemunoz1-ui/sports-model", "HOSTED_NATIVE_REQUIRED")
        pins = dict(run=os.getenv("GITHUB_RUN_ID"), attempt=os.getenv("GITHUB_RUN_ATTEMPT"),
                    sha=os.getenv("GITHUB_SHA"))
    else:
        _need(re.fullmatch("[a-f0-9]{64}",pins.get("manifest_sha256","")), "REPLAY_PIN_REQUIRED")
    _need((str(run),str(attempt),sha)==(str(pins["run"]),str(pins["attempt"]),pins["sha"]),
          "NATIVE_PIN_MISMATCH")
    league = track.split("-")[0].lower()
    roots = [Path(inputs)/name for name in (league,f"evidence-{league}-{day}-{run}-{attempt}")]
    found = [p for p in roots if p.exists() or p.is_symlink()]
    _need(len(found)==1 and found[0].is_dir() and not found[0].is_symlink(),"NATIVE_STAGE_CENSUS")
    root = found[0]
    if "manifest_sha256" in pins:
        _need(sha256((root/"stage_manifest.json").read_bytes()).hexdigest()==pins["manifest_sha256"],
              "NATIVE_MANIFEST_MISMATCH")
    return root,league


def load_verified(inputs, track, day, run, attempt, sha, *, pins=None):
    """Use current Actions identity on issue. Replay pins come from the trusted archive."""
    root,league = _location(inputs,track,day,run,attempt,sha,pins)
    from scripts import register_daily_card as registry, canonical_forecasts as canonical
    from scripts.research_coverage_readback import check_model_identity
    from scripts.card_summary_evidence import event_reviews
    context = dict(date=day,run_id=str(run),run_attempt=str(attempt),source_sha=sha)
    path,receipt = registry.validate_stage(root,league,context)
    _need(path and not receipt.get("research_only") and receipt.get("registration_eligible",True) is True
          and not receipt.get("market_overlay"), "NATIVE_REGISTRATION_HELD")
    card = json.loads(path.read_bytes())
    canonical.firewall(card)
    check_model_identity(league,card["forecasts"])
    review_file = (root if league in ("nfl","cbb") else path.parent)/"forecast_review.json"
    review = json.loads(review_file.read_bytes())
    _need(review["action_authority"] is False and review["parent_input_cutoff_utc"]==card["as_of_utc"]
          and review["parent_writer_utc"]==card["generated_at_utc"]
          and instant(card["as_of_utc"]) <= instant(card["generated_at_utc"])
          <= instant(review["created_at_utc"]) <= instant(receipt["finished_at_utc"]), "REVIEW_CLOCK")
    return dict(root=root,track=track,league=league,card=card,receipt=receipt,
                rows={r["event_id"]:r for r in card["forecasts"]},reviews=event_reviews(card,review))


def _nfl(stage,row,quote):
    from scripts import nfl_contract_products as products, nfl_product_registry as registry
    from .hosted import personnel_gate
    root,r = stage["root"],stage["receipt"]
    eid,product = row["event_id"],quote["product"]
    path = root/r["nfl_personnel_path"]
    _need(sha256(path.read_bytes()).hexdigest()==r["nfl_personnel_sha256"],"NFL_PERSONNEL_HASH")
    doc = json.loads(path.read_bytes())
    _need(doc["cutoff_utc"]==stage["card"]["as_of_utc"] and doc["date"]==r["date"],"NFL_PERSONNEL_TIME")
    personnel_gate(doc["events"][eid],(row["away_team"],row["home_team"]))
    path = root/"nfl-products/index.json"
    _need(r["nfl_product_index"]=="nfl-products/index.json"
          and sha256(path.read_bytes()).hexdigest()==r["nfl_product_index_sha256"],"NFL_INDEX")
    index = json.loads(path.read_bytes())
    binding = index["binding"]
    _need(binding["native_card_sha256"]==r["card_sha256"] and binding["code"]==r["code_sha"]
          and binding["run"]==r["run_id"] and quote["settlement"]==products.SETTLEMENT,"NFL_BINDING")
    refs = [v for v in index["receipts"] if v["event_id"]==eid and v["product"]==product]
    _need(len(refs)==1,"NFL_UNAVAILABLE_OR_AMBIGUOUS")
    ref = refs[0]
    old = products.readback(path.parent,ref)
    checkpoint = json.loads((path.parent/"commits"/ref["product_key"]/"commit.json").read_bytes())
    _need(checkpoint["ref"]==ref and checkpoint["binding"]==binding,"NFL_CHECKPOINT")
    registry.verify_product_evidence(path.parent,checkpoint["evidence"],old,binding,row,doc["cutoff_utc"])
    if product=="moneyline":
        p=old["model_parent"]["native_decisive_home"]
        tie=old["model_parent"]["fitted_tie_rate"]
        if quote["side"]=="AWAY":
            p=1-p
        return old["source"]["procedure"],dict(win=p*(1-tie),push=tie,loss=(1-p)*(1-tie))
    from pipelines.cards.forecast_review import score_contract
    law=json.loads((path.parent/"evidence"/eid/product/"selected_law.json").read_bytes())
    return old["source"]["procedure"],score_contract(law,quote)


def _score(stage,row,quote):
    from pipelines.cards import forecast_review as review
    from scripts import canonical_cbb, canonical_forecasts, card_admission
    league,card,root = stage["league"],stage["card"],stage["root"]
    event = row["event_id"]
    item = stage["reviews"][event]
    _need(item["timing"]=="PRE_START" and item.get("market_input") is not True,"NON_NATIVE_REVIEW")
    card_admission.reject_graded_pregame(row)
    product = quote["product"]
    if league=="nfl":
        return _nfl(stage,row,quote)
    if league=="cbb":
        proof=canonical_cbb.winner(card,row,root/"native"/(event.split(":")[1]+".npz"))
        _need(review.cbb_products(row)==item["products"],"CBB_LAW_MISMATCH")
    elif league in canonical_forecasts.LEAGUES:
        # Only this verified event needs to still be pregame.
        (_,proof),=canonical_forecasts.card_rows(dict(card,forecasts=[row]),stage["receipt"]["finished_at_utc"])
        if league in ("nba","nhl"):
            from models.current import availability
            availability.verify(row,item,root/"card",card["as_of_utc"])
        if league=="wnba" and product!="moneyline":
            _need(review.wnba_products(row,card["as_of_utc"])==item["products"],"WNBA_LAW_MISMATCH")
    else:
        raise ValueError("NO_CANONICAL_BINARY_NATIVE_ROUTE")
    _need(proof["output_hash"]==_hash(row),"NATIVE_PROOF")
    if product=="moneyline":
        _need(quote["settlement"]==review.BINARY_SETTLEMENT[league],"NATIVE_ML_SETTLEMENT")
        p=proof["probabilities"]["analytic"]
        if quote["side"]=="AWAY":
            p=1-p
        return row["model_id"],dict(win=p,push=0.,loss=1-p)
    law=item["products"].get(product)
    _need(law and law["league"]==league and law["product"]==product,"NATIVE_LAW_UNAVAILABLE")
    return law["model_id"],review.score_contract(law,quote)


def _check_quote(q):
    market={"moneyline":"ML","margin":"ATS","total":"TOTAL"}.get(q["product"])
    _need(market and valid_line(market,q["line"]) and
          q["side"] in (("OVER","UNDER") if market=="TOTAL" else ("HOME","AWAY")), "NATIVE_TERMS")


def _mass(raw):
    _need(not raw.get("half_win") and not raw.get("half_loss"),"SPLIT_SETTLEMENT")
    mass={k:raw[k] for k in ("win","push","loss")}
    _need(all(type(v) in (float,int) and math.isfinite(v) and 0<=v<=1 for v in mass.values())
          and abs(sum(mass.values())-1)<1e-10 and mass["push"]<1,"NATIVE_MASS")
    return mass


def price(stage,event_id,quote):
    _check_quote(quote)
    row=stage["rows"][event_id]
    _need(event_id in stage["receipt"]["verified_event_ids"] and row["forecast_status"]=="FORECAST_GENERATED"
          and row["home_team"]==quote["home"] and row["away_team"]==quote["away"]
          and instant(row["start_time_utc"])==instant(quote["event_start"]),"NATIVE_FIXTURE")
    model,mass=_score(stage,row,quote)
    return model,_mass(mass)


def verify(inputs,plan,quote,*,pins=None):
    """Return only verified win/push/loss. Do not read probabilities from a quote."""
    _check_quote(quote)
    _need(all(plan[k]==quote[k] for k in ("provider_event_id","home","away","product","side","line","settlement"))
          and instant(plan["event_start"])==instant(quote["event_start"]),"NATIVE_QUOTE_BINDING")
    stage=load_verified(inputs,plan["league"],plan["day"],plan["run"],plan["attempt"],plan["sha"],pins=pins)
    row=stage["rows"][plan["event_id"]]
    deadline=min(instant(row["start_time_utc"]),instant(row.get("pregame_cutoff_utc") or row["start_time_utc"]))
    _need(instant(stage["receipt"]["finished_at_utc"])<=instant(plan["frozen_at"])<instant(plan["cutoff"])<deadline
          and instant(row["start_time_utc"]).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()==plan["day"],
          "NATIVE_CLOCK")
    _need(_hash(row)==plan["forecast_sha256"],"NATIVE_FORECAST_BINDING")
    model,mass=price(stage,plan["event_id"],quote)
    versions=[s for s in model.split(".") if re.fullmatch("v[0-9]+(?:_[0-9]+)*",s)]
    # Hash-versioned residual children carry their own procedure fingerprint.
    version=versions[-1] if versions else model.split(".")[-1]
    _need(model==plan["model_id"] and (versions or re.fullmatch("[a-f0-9]{16,64}",version))
          and version==plan["model_version"],"NATIVE_VERSION")
    return mass
