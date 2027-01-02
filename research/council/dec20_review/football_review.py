"""Offline structural checks only. No fitting, forecasting, publishing or wagering."""
import math
from datetime import datetime
from collections import defaultdict

QB = "nfl.integrated_context.qb.v1.research"
MARGIN = "nfl.margin.full_support.research.ad4017ccf0663e24"
TOTAL = "nfl.integrated_context.combined.v1.research.official_designations.total.v1"
MODELS = {"moneyline": QB, "margin": MARGIN, "total": TOTAL}

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def _utc(s):
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    require(dt.utcoffset() is not None, "missing timezone")
    return dt

def review_nfl_contracts(rows, event, validate):
    """Run the pinned repo validator first, then enforce independent identities.
    No authority is conveyed. The caller supplies scripts.nfl_contract_products.validate.
    event must be furnished by an independent dated fixture census.
    """
    require(len(rows) == 3, "need 3 separate NFL products")
    require({x["product"] for x in rows} == set(MODELS), "product set")
    for r in rows:
        validate(r)
        require(r["league"] == "NFL" and r["action_authority"] is False and r["official_units"] == 0, "authority")
        for k in ("event_id", "home_team", "away_team"):
            require(event[k] and event[k] == r[k], "event identity")
        start = _utc(event["start_time_utc"])
        require(start == _utc(r["start_time_utc"]), "kickoff")
        require(_utc(r["input_cutoff_utc"]) <= _utc(r["issued_utc"]) < start, "post-start")
        p = r["product"]
        parent = r["model_parent"]
        require(r["source"]["procedure"] == parent["model_id"] == MODELS[p], "model identity")
        if p == "margin":
            require(parent["provenance"]["parent_model_id"] == QB, "margin lineage")
        if p == "total":
            require(parent["run_id"] and parent["receipt"]["selected_run_id"] == parent["run_id"], "total receipt")
    return "STRUCTURE_ONLY"

def _check_pmf(pmf, valid):
    require(pmf and set(pmf) <= valid and all(type(k) is int for k in pmf), "unsupported scoring")
    require(all(type(v) in (int,float) and math.isfinite(v) and 0 <= v <= 1 for v in pmf.values()), "invalid probability")
    require(math.isclose(sum(pmf.values()), 1., rel_tol=0, abs_tol=1e-12), "mass")

def overtime_support(score, phases, *, input_phase, tolerance=1e-10, limit=128):
    """Expand one tied REGULATION score with externally supplied joint period laws.

    phases = (OT1, OT2, OT3+) where each mapping is {first_team_delta:
    (probability, {second_team_delta: conditional_probability})}. Each period
    uses fixed team coordinates. Feed order-marginalized laws that account for
    possession order. A stationary OT3+ kernel repeats on ties. No conditioning
    on realized outcomes. Return unresolved tail separately. No renormalization.
    """
    require(input_phase == "REGULATION" and type(score) is int and score >= 0, "need regulation tie only")
    require(len(phases) == 3 and 0 <= tolerance < 1 and type(limit) is int and limit >= 3, "invalid expansion")
    laws = []
    for pmf, valid in zip(phases, ({0,3,6,7,8}, {0,3,6,8}, {0,2})):
        _check_pmf({a:p for a,(p,_) in pmf.items()}, valid)
        law = []
        for a,(pa,other) in pmf.items():
            _check_pmf(other, valid)
            law += [(a,b,pa*pb) for b,pb in other.items() if pa*pb > 0]
        laws.append(law)
    pending = {score:1.0}
    finals = defaultdict(float)
    for i in range(limit):
        next_ties = defaultdict(float)
        for s,mass in pending.items():
            for a,b,w in laws[min(i,2)]:
                if a == b:
                    next_ties[s+a] += mass*w
                else:
                    finals[s+a,s+b] += mass*w
        pending = next_ties
        if sum(pending.values()) <= tolerance:
            break
    tail = sum(pending.values())
    require(abs(math.fsum(finals.values())+tail-1.) < 1e-9, "mass lost")
    return dict(finals),tail
