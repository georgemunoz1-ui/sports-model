"""Cumulative receipt readback, independent of publication and wagering.

Rebuild from the canonical ledgers on every read. Never append synthetic picks
or grant authority. The frozen Pacific boundary is shared with graded.py.
"""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re

from . import candidate, paired_registration
from .empirical import TRACKS
from .graded import _receipt, _observation
from .oos_audit import _groups, run_oos_lambda_audit
from .select_pick import bh, instant, is_approved

FIRST_TEST_DATE = candidate.START
PRODUCTS = {"moneyline": "ML", "margin": "ATS", "total": "TOTAL"}
GATES = ("n_picks", "n_games", "bh_pass", "lam_fold_ci_lo", "brier_d_ci_hi")


def _track(league, model):
    if league == "CFB":
        for division in ("FBS", "FCS"):
            if model.startswith("cfb." + division.lower() + "."):
                return "CFB-" + division
    if league not in TRACKS:
        raise ValueError("UNBOUND_TRACK")
    return league


def _bucket(s, passed):
    gates = dict(n_picks=s["n_picks"] >= 200, n_games=s["n_games"] >= 100,
                 bh_pass=passed, lam_fold_ci_lo=s["lam_fold_ci_lo"] is not None
                 and s["lam_fold_ci_lo"] > 0, brier_d_ci_hi=s["brier_d_ci_hi"] is not None
                 and s["brier_d_ci_hi"] < 0)
    keep = ("model_id", "settlement_id", "n_picks", "n_games", "n_dates", "revisions",
            "lam_hat", "lam_fold_ci_lo", "brier_d_ci_hi", "oos_brier_delta", "p_value")
    metrics = {k:s[k] for k in keep}
    metrics["bh_pass"] = passed
    valid = is_approved(**{k:metrics[k] for k in (*GATES, "lam_hat", "oos_brier_delta")})
    return dict(metrics, model_version=s.get("model_version"), training_only_dates=s.get("training_only_dates", []), gates=gates, remaining_picks=max(0, 200-s["n_picks"]),
                remaining_games=max(0, 100-s["n_games"]), missing_fit_dates=s["unavailable_dates"],
                passes_oos=valid and not s["unavailable_dates"])


def _matrix(rows, *, prospective=False):
    cells = {track:{market:dict(contracts=0, excluded={}, buckets=[])
                    for market in PRODUCTS.values()} for track in TRACKS}
    stats, _ = run_oos_lambda_audit(rows, first_test_date=FIRST_TEST_DATE, prospective=prospective)
    # Missing cells stay in the family at p=1. Additional models and settlement
    # rules are separate hypotheses. Never correct only the promising subset.
    occupied = {(s["league"], s["market_type"]) for s in stats}
    family = {i:s["p_value"] for i,s in enumerate(stats)}
    family.update({(t,m):1. for t in cells for m in cells[t] if (t,m) not in occupied})
    decisions = bh(family)
    for i,s in enumerate(stats):
        cells[s["league"]][s["market_type"]]["buckets"].append(_bucket(s, decisions[i]))
    return cells, len(family)


def _verify(root, grade, nfl, receipt, row, as_of):
    q = receipt["quote"]
    if (not q.get("clock_basis") or receipt.get("sportsbook_terms_verified") is not True
            or instant(row["resolved_at"]) > as_of
            or instant(receipt["start_time_utc"]) != instant(row["start_time_utc"])
            or any(q[k] != receipt[k+"_team"] for k in ("away","home"))):
        raise ValueError("CONTRACT_BINDING")
    sha = q["source_sha256"]
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("QUOTE_SHA")
    blob = root/"nfl_products"/"sources"/sha if nfl else root/"market_products"/"sources"/(sha+".json")
    if sha256(blob.read_bytes()).hexdigest() != sha:
        raise ValueError("QUOTE_BYTES")
    final = grade if nfl else grade["result_source"]
    if not instant(row["start_time_utc"]) < instant(final["fetched_at_utc"]) <= instant(row["resolved_at"]):
        raise ValueError("FINAL_CLOCK")
    if nfl:
        terms = receipt["terms"]
        if (receipt["product"] != q["product"] or grade["product"] != q["product"]
                or any(terms[k] != q[k] for k in ("side","line")) or terms["period"] != q["settlement"]):
            raise ValueError("NFL_TERMS")
    elif (final["status"] != "FINAL" or final["score_period"] != "FULL_GAME"
          or any(final[k] != receipt[k] for k in ("league","event_id","away_team","home_team"))
          or instant(final["start_time_utc"]) != instant(row["start_time_utc"])):
        raise ValueError("FINAL_IDENTITY")
    scores = grade["settled"] if nfl else final
    h, a = scores["home_score"], scores["away_score"]
    if any(type(x) is not int or x < 0 for x in (h,a)):
        raise ValueError("FINAL_SCORE")
    side, market, line = row["side"], row["market_type"], row["line"]
    if market == "TOTAL":
        edge = h + a - line
        if side == "under":
            edge = -edge
    else:
        edge = (h-a if side == "home" else a-h) + (line if market == "ATS" else 0)
    if edge == 0 or int(edge > 0) != row["outcome"]:
        raise ValueError("SETTLEMENT_MISMATCH")


def _selection_index(values):
    """Legacy forecast_receipt_id rows describe winner sidecars, not product receipts."""
    index, ids = {}, set()
    for raw in values:
        item = json.loads(raw)
        if "receipt_sha256" not in item:
            continue
        key, identity = item["receipt_sha256"], item["decision_id"]
        if not all(re.fullmatch("[0-9a-f]{64}", x) for x in (key, identity)):
            raise ValueError("INVALID_SELECTION_ID")
        if key in index or identity in ids:
            raise ValueError("DUPLICATE_SELECTION")
        ids.add(identity)
        index[key] = item
    return index


def _decision(contract, row, selections):
    """Require a frozen product decision AND its matching graded ledger entry.

    No producer means no eligible observations. A classified winner or an event ID
    alone cannot establish who selected this particular priced product.
    """
    link = contract.get("research_selection")
    item = selections.get(row["snapshot_hash"])
    if link is None or item is None:
        return "MISSING_SELECTION_LINK", None
    if (link["decision_id"] != item["decision_id"] or item["event_id"] != row["event_id"]
            or item["decision_class"] != link["disposition"]
            or item["action_authority"] is not False
            or not instant(row["captured_at"]) <= instant(link["decision_at_utc"]) <= instant(row["issued_at"])):
        raise ValueError("SELECTION_BINDING")
    if link["disposition"] == candidate.CLASS:
        if (candidate.encode(item) != candidate.encode(candidate.entry(contract,row["snapshot_hash"]))
                or link["model_prob"] != row["model_prob"] or link["fair_prob"] != row["fair_prob"]
                or row["date"] < FIRST_TEST_DATE):
            raise ValueError("CANDIDATE_BINDING")
        row["model_version"] = link["model_version"]
        return candidate.CLASS, item["decision_id"]
    if link["disposition"] == "SELECT":
        if (item.get("selection_decision", "SELECT") != "SELECT" or item.get("blocking_reasons")
                or link.get("blocking_reasons") or link.get("reason") == "FIT_QUARANTINE"):
            raise ValueError("CONFLICTING_SELECT")
        return "SELECT", item["decision_id"]
    return "NON_SELECT", item["decision_id"]


def _large_gap(row):
    return candidate.gap(row["model_prob"],row["fair_prob"]) >= Decimal("0.12")


def _partition(candidates, exclusions):
    # Apply holds across the fixture before selecting one issue per contract.
    # A later SELECT cannot rescue an earlier unlinked or rejected issue.
    flagged = {(r["league"], r["event_id"]) for r in candidates
               if _large_gap(r)
               or r["disposition"] == "FIT_QUARANTINE"}
    # Unversioned holds cannot be bypassed by a later versioned refresh.
    def scope(r):
        return tuple(r[k] for k in ("league","market_type","model_id","settlement_id","event_id"))
    unversioned = {scope(r) for r in candidates if not r.get("model_version")}
    groups, revisions = _groups(candidates)
    for (track, product, *_), n in revisions.items():
        exclusions[track, product, "REVISION"] += n
    rows, diagnostics = [], []
    for key, games in groups.items():
        for _, _, _, row, _ in games.values():
            if _large_gap(row):
                row["disposition"] = "QUARANTINE_12PP"
            elif (row["league"], row["event_id"]) in flagged:
                row["disposition"] = "FIT_QUARANTINE"
            elif row["disposition"] == candidate.CLASS and scope(row) in unversioned:
                row["disposition"] = "NON_SELECT"
            if row["date"] >= FIRST_TEST_DATE:
                diagnostics.append(row)
            if row["disposition"] == candidate.CLASS and row["date"] >= FIRST_TEST_DATE:
                rows.append(row)
            else:
                exclusions[key[0],key[1],row["disposition"]] += 1
    return rows, diagnostics


def report(root, diagnostic_rows=None):
    """Read all product grades and count unpaired ledgers only as inventory."""
    rows, candidates, diagnostics = [], [], []
    exclusions, scanned = Counter(), Counter()
    now = datetime.now(timezone.utc)
    errors, inventory = [], {}
    try:
        for name in ("ledger", "selection_ledger"):
            values = (root/(name+".jsonl")).read_bytes().splitlines()
            inventory[name] = len(values)
            if name == "selection_ledger":
                selections = _selection_index(values)
                inventory["product_links"] = len(selections)
                inventory["decision_classes"] = dict(Counter(json.loads(x)["decision_class"] for x in values))
        # Pregame receipts are inventory only. Never admit a price pair as
        # an outcome, or infer durable registration from local file presence.
        paired = paired_registration.inventory(root)
        inventory["paired_receipts"] = paired["registered"]
        inventory["paired_candidates_pending_certified_grade"] = paired["candidates"]
        path = root/candidate.LEDGER
        frozen = _selection_index(path.read_bytes().splitlines()) if path.exists() else {}
        if (any(v["decision_class"] != candidate.CLASS for v in frozen.values())
                or any(v["decision_class"] == candidate.CLASS for v in selections.values())
                or frozen.keys() & selections.keys()):
            raise ValueError("CANDIDATE_LEDGER_CONFLICT")
        inventory["registered_candidates"] = len(frozen)
        selections.update(frozen)
        source = root/"market_products/grades.jsonl"
        nfl_dir = root/"nfl_products/grades"
        if not nfl_dir.is_dir():
            raise ValueError("MISSING_NFL_GRADES")
        market = source.read_bytes().splitlines()
        nfl_files = sorted(nfl_dir.glob("*.json"))
        inputs = [(False, None, x) for x in market] + [(True,p.stem,p.read_bytes()) for p in nfl_files]
        seen, receipts = set(), set()
        for nfl, stem, raw in inputs:
            grade = json.loads(raw)
            uid = grade["product_key" if nfl else "grade_id"]
            if (nfl and uid != stem) or (nfl, uid) in seen:
                raise ValueError("DUPLICATE_OR_WRONG_GRADE")
            seen.add((nfl, uid))
            contract, _ = _receipt(root, grade, nfl)
            if grade["receipt_sha256"] in receipts:
                raise ValueError("DUPLICATE_RECEIPT")
            receipts.add(grade["receipt_sha256"])
            model = contract["source"]["procedure"] if nfl else contract["model_id"]
            track = _track(contract["league"], model)
            product = PRODUCTS[contract["quote"]["product"]]
            scanned[track,product] += 1
            try:
                row = _observation(root, grade, nfl)
            except ValueError as exc:
                if str(exc) not in {"PUSH_OR_NONDECISION", "UNCERTIFIED_RESEARCH_RECEIPT", "NO_EXECUTABLE_CLOCK"}:
                    raise
                exclusions[track,product,str(exc)] += 1
                continue
            _verify(root, grade, nfl, contract, row, now)
            if nfl:
                reg = json.loads((root/"nfl_products/registry.json").read_bytes())["products"][uid]
                registered = instant(reg["registered_at_utc"])
                if (reg["ref"]["receipt_sha256"] != row["snapshot_hash"] or
                        not instant(row["issued_at"]) <= registered < min(
                            instant(row["start_time_utc"]), instant(row["expires_at"]))):
                    raise ValueError("NFL_WRITER_BINDING")
            # Symmetry is exact. The power solver can return 0.5000000000000001
            # on -110/-110, losing the inclusive boundary on just one side.
            q = contract["quote"]
            if q["american_odds"] == q["opposite_american_odds"]:
                row["fair_prob"] = .5
            disposition, selection_id = _decision(contract, row, selections)
            if (contract.get("research_selection") or {}).get("disposition") in {
                    "FIT_QUARANTINE", "QUARANTINE_12PP"}:
                disposition = "FIT_QUARANTINE"
            if track == "NFL" and product == "ML":
                row["quarantine_gap"] = contract.get("quarantine_gap")
            candidates.append(dict(row, league=track, disposition=disposition, selection_id=selection_id))
        rows, diagnostics = _partition(candidates, exclusions)
        cells, family = _matrix(rows, prospective=True)
    except (OSError, TypeError, KeyError, ValueError, ArithmeticError, AttributeError) as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        cells, family = _matrix([])
    for (t,m), n in scanned.items():
        cells[t][m]["contracts"] = n
    for (t,m,reason), n in exclusions.items():
        cells[t][m]["excluded"][reason] = n
    if not errors and diagnostic_rows is not None:
        diagnostic_rows.extend(diagnostics)
    return dict(schema="sports.forward_qualification.v3",
                diagnostic_n_picks=None if errors else len(diagnostics),
                diagnostic_n_games=None if errors else len({(r["league"], r["event_id"]) for r in diagnostics}),
                qualification_basis=candidate.RULE, monitored_selects=sum(r["disposition"]=="SELECT" for r in diagnostics), first_test_date=FIRST_TEST_DATE,
                status="INVALID_LEDGER" if errors else "RESEARCH_ONLY", errors=errors,
                input_contracts=sum(scanned.values()), eligible_including_training=None if errors else len(rows),
                unpaired_inventory=inventory, tracks=cells, family_size=family,
                action_authority=False, publication_eligible=False, market_overlay=False,
                official_units=0, selection="NO_PICK")


if __name__ == "__main__":
    from .empirical import ROOT
    result = report(ROOT/"data/grading/canonical")
    print(json.dumps(result, allow_nan=False, sort_keys=True, indent=2))
    raise SystemExit(bool(result["errors"]))
