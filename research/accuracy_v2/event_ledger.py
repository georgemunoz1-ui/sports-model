"""Post-settlement diagnostics only. Never use these rows for qualification.

The caller supplies verified, same-side conditional probabilities and any
receipt-bound NFL bridge. A digest verifies transport, not source authenticity.
"""
from decimal import Decimal
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from statistics import NormalDist
import re

from .live_margin import finite
from .candidate import CLASS, gap
from .quarantine import decompose_quarantine_gap, model_moments

IDENTITY = ("league", "event_id", "market_type", "model_id", "settlement_id")
FIELDS = ("event_id model_prob market_prob outcome model_brier market_brier "
          "mu_mod mu_mkt sigma_mod sigma_mkt mu_component_pp sigma_component_pp "
          "sigma_ratio shape_pp scale_status method disposition").split()
ALIASES = dict(mu_mkt="mu_mkt_proxy", sigma_mkt="sigma_mkt_proxy",
               mu_component_pp="mu_pp", sigma_component_pp="sigma_pp")
COMPONENTS = ("mu_mod", "sigma_mod", "mu_mkt_proxy", "sigma_mkt_proxy",
              "mu_pp", "sigma_pp", "sigma_ratio", "shape_pp")


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _encode(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def make_record(row, bridge=None):
    """Normalize a graded._observation. NFL decomposition uses away orientation."""
    p, q, y = row["model_prob"], row["fair_prob"], row["outcome"]
    market, side = row["market_type"], row["side"]
    _require(all(isinstance(row[k], str) and row[k].strip() for k in IDENTITY),
             "BAD_IDENTITY")
    _require(re.fullmatch("[0-9a-f]{64}", row["snapshot_hash"]), "BAD_RECEIPT")
    _require(finite(p, q) and 0 <= p <= 1 and 0 < q < 1 and type(y) is int and y in (0,1),
             "BAD_DECISION")
    _require(market in ("ML", "ATS", "TOTAL") and
             side in (("under","over") if market == "TOTAL" else ("away","home")) and
             (row["line"] is None if market == "ML" else finite(row["line"])), "BAD_TERMS")
    supported = (row["league"], market, row["settlement_id"]) == (
        "NFL", "ML", "FULL_GAME_OT_REGULAR")
    parts = dict.fromkeys(COMPONENTS)
    method = None
    status = "MISSING_NATIVE_BRIDGE" if supported else "UNSUPPORTED_METHOD"
    if bridge is not None:
        _require(supported, "WRONG_BRIDGE_SCOPE")
        sign = 1 if side == "away" else -1
        a, b = (p, q) if sign == 1 else (1-p, 1-q)
        rebuilt = decompose_quarantine_gap(bridge["mu_mod"], bridge["sigma_mod"],
                                           bridge["mu_mkt_proxy"], a, b)
        for k, v in rebuilt.items():
            actual = bridge[k]
            _require((finite(actual) and math.isclose(actual, v, rel_tol=1e-12, abs_tol=1e-11))
                     if finite(v) else (type(actual) is type(v) and actual == v),
                     "BRIDGE_MISMATCH_" + k)
        status, method = rebuilt["status"], rebuilt["method"]
        parts = {k:rebuilt[k] for k in COMPONENTS}
        # Keep native moments away-oriented, sign contributions for the scored side.
        if status == "DIAGNOSTIC":
            for k in ("mu_pp", "sigma_pp", "shape_pp"):
                parts[k] *= sign
            _require(math.isclose(parts["mu_pp"] + parts["sigma_pp"] + parts["shape_pp"],
                                  100*(p-q), rel_tol=0, abs_tol=1e-10), "GAP_MISMATCH")
        elif status == "UNIDENTIFIED_MARKET_SCALE":
            # Only the path holding the native SD fixed exists. It is not
            # the symmetric split. Never impute a market SD or a remainder.
            method = "GAUSSIAN_LOCATION_ONLY_FIXED_NATIVE_SD"
            cdf = NormalDist().cdf
            parts["mu_pp"] = sign * 100 * (
                cdf(parts["mu_mod"] / parts["sigma_mod"]) -
                cdf(parts["mu_mkt_proxy"] / parts["sigma_mod"]))
    sigma_status = {"DIAGNOSTIC":"proxy", "UNIDENTIFIED_MARKET_SCALE":"missing",
                    "MISSING_NATIVE_BRIDGE":"unverified", "UNSUPPORTED_METHOD":"unsupported"}[status]
    # Mirror forward_qualification._partition at the inclusive boundary.
    large = gap(p,q) >= Decimal("0.12")
    selection = row.get("selection_disposition", row.get("disposition", "UNLINKED"))
    link = row.get("selection_id")
    _require(selection in ("UNLINKED","MISSING_SELECTION_LINK","NON_SELECT","SELECT",CLASS,
                           "FIT_QUARANTINE","QUARANTINE_12PP"), "BAD_SELECTION")
    if link is not None:
        _require(re.fullmatch("[0-9a-f]{64}", link), "BAD_SELECTION_ID")
    _require(selection not in ("SELECT","NON_SELECT",CLASS) or link is not None, "UNBOUND_SELECTION")
    _require(selection not in ("UNLINKED","MISSING_SELECTION_LINK") or link is None, "SPURIOUS_LINK")
    _require(selection != "QUARANTINE_12PP" or large, "GAP_DISPOSITION_CONFLICT")
    return dict({k:row[k] for k in (*IDENTITY, "side", "line", "snapshot_hash")},
                **({"model_version":row["model_version"]} if "model_version" in row else {}), model_prob=p, market_prob=q, outcome=y, model_brier=(p-y)**2,
                market_brier=(q-y)**2, sigma_status=sigma_status, scale_status=status, method=method,
                disposition="QUARANTINE_12PP" if large else selection,
                gap_band="GE_12PP" if large else "LT_12PP",
                selection_disposition=selection, selection_id=link,
                moment_side="away" if bridge else None, action_authority=False,
                official_units=0, market_overlay=False, publication_eligible=False,
                **parts, **{k:parts[v] for k,v in ALIASES.items()})


def _validate(records):
    _require(records, "EMPTY_LEDGER")
    keys, receipts, selections = set(), set(), set()
    for r in records:
        _require(isinstance(r,dict) and set(FIELDS) <= r.keys(), "MISSING_FIELD")
        key = tuple(r[k] for k in IDENTITY) + (r.get("model_version"),)
        _require(key not in keys and r["snapshot_hash"] not in receipts, "DUPLICATE_DECISION")
        _require("selection_id" in r and "selection_disposition" in r, "MISSING_SELECTION")
        if r["selection_id"] is not None:
            _require(r["selection_id"] not in selections, "DUPLICATE_SELECTION")
            selections.add(r["selection_id"])
        keys.add(key)
        receipts.add(r["snapshot_hash"])
        bridge = None
        if r["method"] is not None:
            p, q = r["model_prob"], r["market_prob"]
            if r["side"] == "home":
                p, q = 1-p, 1-q
            bridge = decompose_quarantine_gap(r["mu_mod"], r["sigma_mod"], r["mu_mkt"], p, q)
        expected = make_record(dict(r, fair_prob=r["market_prob"]), bridge)
        _require(_encode(expected) == _encode(r), "ROW_MISMATCH")
    return records


def read_ledger(path, expected_sha256):
    raw = Path(path).read_bytes()
    _require(sha256(raw).hexdigest() == expected_sha256, "LEDGER_DIGEST")
    records = [json.loads(line) for line in raw.splitlines()]
    _require(raw == b"".join(_encode(r)+b"\n" for r in records), "NONCANONICAL_LEDGER")
    return _validate(records)


def write_ledger(path, records):
    """Write once and reread from disk. Retain returned digest independently."""
    rows = _validate(list(records))
    raw = b"".join(_encode(r)+b"\n" for r in rows)
    digest = sha256(raw).hexdigest()
    with Path(path).open("xb") as out:
        out.write(raw)
    saved = read_ledger(path, digest)
    large = [r for r in saved if r["gap_band"] == "GE_12PP"]
    return dict(sha256=digest, rows=len(saved), quarantine=len(large),
                identified=sum(r["sigma_ratio"] is not None for r in saved),
                identified_quarantine=sum(r["sigma_ratio"] is not None for r in large),
                action_authority=False, market_overlay=False, official_units=0)


def export_history(path):
    """Replay pinned NFL discovery inputs only on hosted research infrastructure."""
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Hosted only")
    from . import empirical, validation as v
    data = empirical.nfl_rows()
    lines = v._lines()
    refs = v._recorded_reference(empirical._csv(empirical.SCORES))
    pins = {k:empirical.PINS[k] for k in (empirical.OOF, empirical.SCORES)}
    records = []
    for season in range(2023, 2026):
        test, pool, tie, _ = v._fold(data, season)
        for r in test:
            if not r["home_margin"]:
                continue
            event = r["game_id"]
            pred = {k:r[k] for k in ("pred_margin","pred_total","p_home")}
            margin, _, weights = v._score_law(pred, pool, tie)
            mu, sd = model_moments(-margin, weights)
            p, q = 1-r["p_home"], 1-refs[event,"moneyline"]
            bridge = decompose_quarantine_gap(mu, sd, -lines[event]["spread"], p, q)
            source = sha256(_encode([pins,event])).hexdigest()
            row = dict(event_id=event, league="NFL", model_id="qb_oof_untimed_discovery",
                       market_type="ML", side="away", settlement_id="FULL_GAME_OT_REGULAR",
                       line=None, snapshot_hash=source, model_prob=p, fair_prob=q,
                       outcome=int(r["home_margin"] < 0))
            records.append(make_record(row, bridge))
    report = write_ledger(path, records)
    _require(tuple(report[k] for k in ("rows","quarantine","identified","identified_quarantine"))
             == (815,158,813,158), "ARCHIVE_CENSUS")
    saved = read_ledger(path, report["sha256"])
    missing = sorted(r["event_id"] for r in saved if r["sigma_status"] == "missing")
    _require(missing == ["2023_02_IND_HOU","2024_17_TEN_JAX"], "ARCHIVE_MISSING_SCALE")
    _require(all(r["mu_component_pp"] is not None and
                 (all(r[k] is None for k in ("sigma_component_pp","shape_pp","sigma_ratio","sigma_mkt"))
                  if r["event_id"] in missing else
                  all(r[k] is not None for k in FIELDS)) for r in saved), "ARCHIVE_FIELDS")
    means = {k:math.fsum(r[k] for r in saved)/len(saved) for k in ("model_brier","market_brier")}
    _require(abs(means["model_brier"]-.22188551780735472)<1e-12 and
             abs(means["market_brier"]-.21020734259274151)<1e-12, "ARCHIVE_BRIER")
    return dict(report, source_sha256=pins, prospective=False, scope="NFL_2023_2025_UNTIMED",
                qualification_eligible=False, missing_sigma=missing, **means)
