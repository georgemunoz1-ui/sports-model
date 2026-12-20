"""Cumulative receipt readback, independent of publication and wagering.

Rebuild from the canonical ledgers on every read. Never append synthetic picks
or grant authority. The frozen Pacific boundary is shared with graded.py.
"""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import re

from .empirical import TRACKS
from .graded import _receipt, _observation
from .oos_audit import run_oos_lambda_audit
from .select_pick import bh, instant, is_approved

FIRST_TEST_DATE = "2026-12-21"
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
    return dict(metrics, gates=gates, remaining_picks=max(0, 200-s["n_picks"]),
                remaining_games=max(0, 100-s["n_games"]), missing_fit_dates=s["unavailable_dates"],
                passes_oos=valid and not s["unavailable_dates"])


def _matrix(rows):
    cells = {track:{market:dict(contracts=0, excluded={}, buckets=[])
                    for market in PRODUCTS.values()} for track in TRACKS}
    stats, _ = run_oos_lambda_audit(rows, first_test_date=FIRST_TEST_DATE)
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


def report(root):
    """Read all product grades and count unpaired ledgers only as inventory."""
    rows, exclusions, scanned = [], Counter(), Counter()
    now = datetime.now(timezone.utc)
    errors, inventory = [], {}
    try:
        for name in ("ledger", "selection_ledger"):
            values = (root/(name+".jsonl")).read_bytes().splitlines()
            inventory[name] = len(values)
            if name == "selection_ledger":
                inventory["decision_classes"] = dict(Counter(json.loads(x)["decision_class"] for x in values))
        source = root/"market_products/grades.jsonl"
        nfl_dir = root/"nfl_products/grades"
        if not nfl_dir.is_dir():
            raise ValueError("MISSING_NFL_GRADES")
        market = source.read_bytes().splitlines()
        nfl_files = sorted(nfl_dir.glob("*.json"))
        inputs = [(False, None, x) for x in market] + [(True,p.stem,p.read_bytes()) for p in nfl_files]
        seen = set()
        for nfl, stem, raw in inputs:
            grade = json.loads(raw)
            uid = grade["product_key" if nfl else "grade_id"]
            if (nfl and uid != stem) or (nfl, uid) in seen:
                raise ValueError("DUPLICATE_OR_WRONG_GRADE")
            seen.add((nfl, uid))
            contract, _ = _receipt(root, grade, nfl)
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
            rows.append(dict(row, league=track))
        cells, family = _matrix(rows)
    except (OSError, TypeError, KeyError, ValueError, ArithmeticError, AttributeError) as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        cells, family = _matrix([])
    for (t,m), n in scanned.items():
        cells[t][m]["contracts"] = n
    for (t,m,reason), n in exclusions.items():
        cells[t][m]["excluded"][reason] = n
    return dict(schema="sports.forward_qualification.v1", first_test_date=FIRST_TEST_DATE,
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
