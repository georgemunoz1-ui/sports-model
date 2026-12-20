"""Read-only screening of committed canonical grades. No registration or repricing."""
import hashlib
import json
import re
from collections import Counter
from zoneinfo import ZoneInfo

from .oos_audit import audit_retained
from .select_pick import instant, devig_power, valid

PT = ZoneInfo("America/Los_Angeles")


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _receipt(root, grade, nfl):
    sha = grade["receipt_sha256"]
    key = grade["product_key" if nfl else "grade_id"]
    _require(all(re.fullmatch("[0-9a-f]{64}", v) for v in (sha,key)), "INVALID_KEY")
    path = root/"nfl_products"/"sources"/sha if nfl else root/"market_products"/"receipts"/(key+".json")
    raw = path.read_bytes()
    _require(hashlib.sha256(raw).hexdigest()==sha, "GRADE_RECEIPT_BINDING")
    saved = json.loads(raw)
    r = saved if nfl else saved["contract"]
    _require(r["event_id"]==grade["event_id"] and r["action_authority"] is False
             and grade["action_authority"] is False and r["official_units"]==0, "GRADE_IDENTITY")
    if nfl:
        _require(r["product_key"]==key and grade["terms"]==r["terms"], "NFL_CONTRACT")
    else:
        _require(r["quote"]==grade["quote"], "MARKET_CONTRACT")
    return r, r["issued_utc"] if nfl else saved["registered_at_utc"]


def _observation(root, g, nfl):
    r, issued = _receipt(root,g,nfl)
    outcome = (g["settled"] if nfl else g)["outcome"].upper()
    _require(outcome in {"WIN","LOSS"}, "PUSH_OR_NONDECISION")
    q = r["quote"]
    _require(r["certified_calibration_eligible"] is True, "UNCERTIFIED_RESEARCH_RECEIPT")
    _require(q.get("observed") and q.get("expires_at") and q.get("executable") is True
             and q.get("clock_basis")!="RETRIEVAL_ONLY", "NO_EXECUTABLE_CLOCK")
    # Both prices must be bound inside the same immutable pregame receipt.
    odds = (q["american_odds"], q["opposite_american_odds"])
    _require(all(type(p) is int and abs(p)>=100 for p in odds), "NO_PAIRED_PRICE")
    fair = devig_power([1+(p/100 if p>0 else -100/p) for p in odds])[0]
    mass = r["probabilities"]
    _require(all(type(mass[k]) in (int,float) and 0<=mass[k]<=1 for k in ("win","loss","push"))
             and abs(mass["win"]+mass["loss"]+mass["push"]-1)<1e-10
             and mass["push"]<1, "INVALID_MASS")
    model = mass["win"]/(mass["win"]+mass["loss"])
    _require(valid(model) and instant(q["observed"]) <= instant(q["retrieved"]) <= instant(issued),
             "MARKET_CLOCK_OR_MODEL")
    end = g["graded_utc" if nfl else "graded_at_utc"]
    return dict(event_id=r["event_id"],league=r["league"],side=q["side"].lower(),
                market_type={"moneyline":"ML","margin":"ATS","total":"TOTAL"}[q["product"]],
                model_id=r["source"]["procedure"] if nfl else r["model_id"],
                settlement_id=q["settlement"],line=q["line"],issued_at=issued,
                captured_at=q["retrieved"],expires_at=q["expires_at"],start_time_utc=q["event_start"],
                date=instant(issued).astimezone(PT).date().isoformat(),resolved_at=end,
                resolved_on=instant(end).astimezone(PT).date().isoformat(),outcome=int(outcome=="WIN"),
                model_prob=model,fair_prob=fair,snapshot_hash=g["receipt_sha256"])


def ledger_screen(root):
    rows, reasons = [], Counter()
    market = root/"market_products/grades.jsonl"
    legacy = market.read_bytes().splitlines() if market.exists() else []
    files = sorted((root/"nfl_products/grades").glob("*.json"))
    errors = 0
    for nfl, items in ((True,files),(False,legacy)):
        for item in items:
            try:
                g = json.loads(item.read_bytes() if nfl else item)
                if nfl:
                    _require(item.stem==g["product_key"],"NFL_GRADE_KEY")
                rows.append(_observation(root,g,nfl))
            except (OSError, KeyError, ValueError, TypeError, AttributeError, ArithmeticError) as exc:
                reason = str(exc)
                if reason not in {"PUSH_OR_NONDECISION","UNCERTIFIED_RESEARCH_RECEIPT","NO_EXECUTABLE_CLOCK"}:
                    errors += 1
                    reason = "INVALID_OR_UNBOUND_GRADE"
                reasons[reason] += 1
    report = audit_retained(rows if not errors else [],first_test_date="2026-12-21")
    if errors:
        report.update(reason="INVALID_LEDGER")
    return dict(report, n_scanned=len(files)+len(legacy), exclusions=dict(reasons))
