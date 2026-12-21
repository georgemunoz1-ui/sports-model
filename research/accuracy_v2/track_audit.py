"""Nine-track replay of the archived cross-sport v1 diagnostic table only.

Never combine this snapshot with the NFL OOF sample or use it for promotion.
The table establishes neither executable prices nor cutoff authentication.
"""
import csv
import hashlib
import io
import math
from datetime import datetime
from statistics import fmean

from .empirical import ROOT, TRACKS

TABLE = "data/research/cross_sport/v1/evaluation.csv"
SHA256 = "87b6a4219d3a24ad9736705b45349688a91f5d6e16adf2d6522c0bbfb774da21"
MARKETS = {"moneyline": "ML", "spread": "ATS", "total": "TOTAL"}


def _stamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("NAIVE_SNAPSHOT_TIME")
    return dt


def summarize(rows):
    cells = {t: {m: dict(scanned=0, excluded=0, n=0, model_brier=None,
                         market_brier=None, gap=None, status="HOLD_NO_PAIR")
                 for m in MARKETS.values()} for t in TRACKS}
    seen, scores = set(), {}
    for r in rows:
        track = r["sport"]
        # Track is the retained model family, not inferred from team names.
        if track == "CFB":
            if not r["model"].startswith("cfb.fbs."):
                raise ValueError("UNBOUND_SUBDIVISION")
            track = "CFB-FBS"
        market = MARKETS[r["market"]]
        cell = cells[track][market]
        cell["scanned"] += 1
        if r["status"] != "EXCLUDED":
            raise ValueError("UNEXPECTED_PRIMARY_COHORT")
        if r["diagnostic_status"] == "EXCLUDED":
            cell["excluded"] += 1
            continue
        if (r["diagnostic_status"] != "ADMITTED" or market != "ML" or track == "MLS"
                or r["side"] != "home" or r["diagnostic_cohort"] != "historical-snapshot"
                or r["diagnostic_quote_vintage"] != "PRE_START_SNAPSHOT_NOT_AUTHENTICATED_AT_CUTOFF"
                or not r["event_id"] or not r["model"] or not r["diagnostic_settlement"]):
            raise ValueError("UNSUPPORTED_SNAPSHOT")
        start = _stamp(r["start"])
        if not (_stamp(r["diagnostic_cutoff"]) <= _stamp(r["diagnostic_writer"]) < start
                and _stamp(r["diagnostic_quote_retrieval"]) < start):
            raise ValueError("SNAPSHOT_CLOCK")
        key = track, market
        event = key + (r["event_id"],)
        if event in seen:
            raise ValueError("DUPLICATE_SNAPSHOT")
        seen.add(event)
        for field, value in (("model", r["model"]), ("settlement", r["diagnostic_settlement"])):
            if cell.setdefault(field, value) != value:
                raise ValueError("MIXED_CONTRACTS")
        p, q, y, delta = (float(r["diagnostic_" + k]) for k in
                          ("p_model", "p_market", "outcome", "delta_brier"))
        if not (0 <= p <= 1 and 0 <= q <= 1 and y in (0, 1)):
            raise ValueError("SNAPSHOT_DOMAIN")
        a, b = (p-y)**2, (q-y)**2
        if not math.isclose(a-b, delta, rel_tol=0, abs_tol=1e-12):
            raise ValueError("BRIER_DISAGREEMENT")
        scores.setdefault(key, []).append((a, b))
    for (track, market), values in scores.items():
        a, b = map(fmean, zip(*values))
        cells[track][market].update(n=len(values), model_brier=a, market_brier=b,
                                    gap=a-b, status="HOLD_UNAUTHENTICATED_SNAPSHOT")
    return cells


def report():
    raw = (ROOT / TABLE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("SNAPSHOT_TABLE_CHANGED")
    return dict(source=TABLE, sha256=SHA256, status="RED/HOLD", action_authority=False,
                publication_eligible=False, official_units=0, market_overlay=False,
                tracks=summarize(csv.DictReader(io.StringIO(raw.decode("utf-8")))))
