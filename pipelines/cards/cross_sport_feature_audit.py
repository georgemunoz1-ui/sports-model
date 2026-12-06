"""Point-in-time feature evidence and one descriptive filter comparison.

These registries are independently reviewed file digest -> path mappings. A row
cannot enroll a protocol, packet, public split, or price. Review of a packet
must bind its normalized extracts to its original source bytes, participant and
side identities, and its independent pre-start timestamp. Protocol review must
verify independent preregistration before the evaluation window. Nothing is
enrolled by default. No feature is inferred from sport, model name, a final, a
closing price, or from the fact a field exists somewhere in an export.
"""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

import numpy as np
from models.common import discrete_research as D
from pipelines.cards import cross_sport_clv_dataset as clv

CATEGORIES = ("opponent_adjusted_strength", "availability", "schedule", "environment",
              "market_structure", "line_location")
REVIEWED_FEATURE_PACKETS = {}
REVIEWED_FILTER_PROTOCOLS = {}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def read_pin(registry, digest):
    path = registry.get(digest)
    check(path is not None, "NOT_INDEPENDENTLY_ENROLLED")
    raw = Path(path).read_bytes()
    check(hashlib.sha256(raw).hexdigest() == digest, "ENROLLED_BYTES_MISMATCH")
    return json.loads(raw)


def protocol():
    check(len(REVIEWED_FILTER_PROTOCOLS) == 1, "ONE_PREDECLARED_PROTOCOL_REQUIRED")
    digest, = REVIEWED_FILTER_PROTOCOLS
    p = read_pin(REVIEWED_FILTER_PROTOCOLS, digest)
    check(p["schema"] == "sports.pit_market_filter_protocol.v1" and
          p["filter"] in ("STEAM", "RLM", "STEAM_AND_RLM") and
          p["endpoint"] == "EVENT_WEIGHTED_FILTER_MINUS_UNFILTERED_CLV_PP", "UNSUPPORTED_PROTOCOL")
    check(p["market"] in ("moneyline", "spread", "total") and isinstance(p["books"],list)
          and all(isinstance(s,str) and s.strip() for s in p["books"])
          and len(set(p["books"])) == len(p["books"]) >= 2, "CROSS_BOOK_PANEL_REQUIRED")
    check(0 < D.finite(p["min_probability_move"]) < 1 and D.finite(p["max_window_seconds"]) > 0 and
          0.5 <= D.finite(p["min_opposing_ticket_share"]) < 1, "PROTOCOL_THRESHOLDS_REQUIRED")
    check(type(p["min_slates"]) is int and p["min_slates"] >= 2 and type(p["min_sports"]) is int
          and p["min_sports"] >= 2 and type(p["seed"]) is int and p["seed"] >= 0,
          "CROSS_SPORT_DESIGN_REQUIRED")
    check(D.stamp(p["registered_at"]) < D.stamp(p["window_start"]) < D.stamp(p["window_end"]),
          "INVALID_PREREGISTRATION_CLOCK")
    if p["filter"] != "STEAM":
        check(p["rlm_reference_book"] in p["books"] and isinstance(p["public_population"],str)
              and p["public_population"] and type(p["min_ticket_count"]) is int and p["min_ticket_count"]>0,
              "PREREGISTERED_RLM_SOURCE_AND_TICKET_POPULATION_REQUIRED")
    D.source_hash(p["independent_anchor_sha256"])
    return digest, p


def identity(r):
    keys = ("sport", "event_id", "model", "market", "clv_selected_side", "clv_selected_line",
            "clv_settlement", "clv_cutoff", "clv_native_parent_sha256")
    return {k:r.get(k) for k in keys}


def source(obs, cutoff):
    # Receipt attests extraction of these values; this helper never treats a
    # self-declared field in the evaluation table as proof of a PIT observation.
    D.source_hash(obs["source_sha256"])
    check(obs["vintage"] == "PREGAME" and D.stamp(obs["published"]) <= D.stamp(obs["retrieved"]) <= cutoff,
          "PREGAME_SOURCE_AND_CLOCK_REQUIRED")


def prob(snapshot):
    a,b = snapshot["decimal_odds"]
    check(D.finite(a)>1 and D.finite(b)>1, "PAIRED_SAME_BOOK_PRICES_REQUIRED")
    return (1/a)/(1/a+1/b)


def clocks_and_signals(packet, cutoff, p, reg):
    check(D.stamp(p["window_start"]) <= cutoff < D.stamp(p["window_end"]) and packet["protocol_sha256"] == reg
          and packet["binding"]["market"] == p["market"], "OUTSIDE_DECLARED_PROTOCOL")
    panel = packet["movement_panel"]
    check(isinstance(panel, dict) and set(panel) == set(p["books"]), "DECLARED_BOOK_PANEL_REQUIRED")
    differences, begins, ends = [], [], []
    for book in p["books"]:
        a,b=panel[book]
        for obj in (a,b):
            source(obj,min(cutoff,D.stamp(packet["independent_anchor_at"])))
            check(obj["book"]==book and obj["binding"]==packet["binding"] and
                  obj["odds_order"]=="SELECTED_OPPOSITE" and obj["kind"]=="BINARY_SAME_CONTRACT_PAIR",
                  "PRICE_SIDE_EVENT_OR_CONTRACT_MISMATCH")
        t0,t1=D.stamp(a["published"]),D.stamp(b["published"])
        check(t0<t1 and D.stamp(a["retrieved"]) <= D.stamp(b["retrieved"]), "TWO_ORDERED_UPDATES_REQUIRED")
        begins.append(t0); ends.append(t1); differences.append(prob(b)-prob(a))
    # All books' earlier snapshots must precede all their later ones. Both
    # endpoints must fall inside the predeclared trailing cutoff window.
    check(max(begins)<min(ends) and (cutoff-min(begins)).total_seconds()<=p["max_window_seconds"],
          "PREDECLARED_MOVEMENT_WINDOW_REQUIRED")
    steam=all(d>=p["min_probability_move"] for d in differences)
    public=packet.get("public_split")
    rlm=None
    if public is not None and p["filter"] != "STEAM":
        source(public,min(cutoff,D.stamp(packet["independent_anchor_at"])))
        check(public["binding"]==packet["binding"] and public["kind"]=="TICKET_COUNTS"
              and public["population"] == p["public_population"] and
              min(begins)<=D.stamp(public["published"]) and D.stamp(public["retrieved"])<min(ends),
              "PRE_MOVE_PUBLIC_TICKET_SPLIT_REQUIRED")
        ns,no=public["selected_tickets"], public["opposing_tickets"]
        check(type(ns) is int and type(no) is int and min(ns,no)>=0 and ns+no>=p["min_ticket_count"], "ACTUAL_TICKET_COUNTS_REQUIRED")
        ref_change=differences[p["books"].index(p["rlm_reference_book"])]
        rlm = ref_change>=p["min_probability_move"] and no/(ns+no)>0.5 and no/(ns+no)>=p["min_opposing_ticket_share"]
    choose=steam if p["filter"]=="STEAM" else (rlm if p["filter"]=="RLM" or rlm is None else steam and rlm)
    return steam,rlm,choose


def feature_columns(row):
    """Derive columns only from verified PIT source and frozen feature lineage."""
    out={"feature_"+cat:"UNKNOWN" for cat in CATEGORIES}
    out.update(feature_audit_reason="NO_ENROLLED_FEATURE_PACKET",feature_filter_protocol_sha256=None,
               feature_evidence_sha256=None,steam_flag=None,rlm_flag=None,feature_filter_selected=None)
    ref=row.get("feature_packet_sha256")
    if not isinstance(ref, str) or ref not in REVIEWED_FEATURE_PACKETS:
        return out
    try:
        packet=read_pin(REVIEWED_FEATURE_PACKETS,ref)
        binding=identity(row)
        check(packet["schema"]=="sports.pit_feature_packet.v1" and binding==packet["binding"]
              and all(isinstance(binding[k],str) and binding[k].strip() for k in binding if k!="clv_selected_line"),
              "EXACT_FROZEN_BINDING_REQUIRED")
        D.source_hash(binding["clv_native_parent_sha256"])
        check(not row.get("start") or D.stamp(packet["start"]) == D.stamp(row["start"]), "START_MISMATCH")
        check(not row.get("clv_writer") or D.stamp(packet["frozen_at"]) == D.stamp(row["clv_writer"]), "WRITER_MISMATCH")
        cutoff=D.stamp(binding["clv_cutoff"])
        check(cutoff<=D.stamp(packet["frozen_at"])<D.stamp(packet["start"]) and
              D.stamp(packet["independent_anchor_at"])<=cutoff, "PREGAME_ANCHOR_REQUIRED")
        D.source_hash(packet["independent_anchor_sha256"])
        local={}
        for category,ob in packet.get("features",{}).items():
            check(category in CATEGORIES,"UNKNOWN_CATEGORY")
            source(ob,min(cutoff,D.stamp(packet["independent_anchor_at"])))
            D.source_hash(ob["value_sha256"])
            state="OBSERVED"
            if "consumed" in ob:
                c=ob["consumed"]
                check(c["parent_sha256"]==binding["clv_native_parent_sha256"] and c["model"]==binding["model"]
                     and c["value_sha256"]==ob["value_sha256"] and isinstance(c["feature_path"],list)
                     and c["feature_path"] and all(isinstance(k,str) and k for k in c["feature_path"]),
                     "EXACT_CONSUMPTION_LINEAGE_REQUIRED")
                D.source_hash(c["runner_lineage_sha256"])
                state="USED"
            local["feature_"+category]=state
        out.update(local,feature_evidence_sha256=ref,feature_audit_reason="NO_EVALUABLE_MARKET_FILTER")
        reg,p=protocol()
        steam,rlm,selected=clocks_and_signals(packet,cutoff,p,reg)
        if out["feature_market_structure"]=="UNKNOWN": out["feature_market_structure"]="OBSERVED"
        out.update(steam_flag=steam,rlm_flag=rlm,feature_filter_selected=selected,
                   feature_filter_protocol_sha256=reg,
                   feature_audit_reason="PUBLIC_TICKET_SPLIT_REQUIRED" if selected is None else "ELIGIBLE_PREGAME_FILTER")
    except (KeyError,TypeError,ValueError,OSError,OverflowError) as exc:
        out["feature_audit_reason"]=str(exc)
    return out


def pooled_filter_audit(rows):
    """Apply one frozen filter and its unfiltered comparator to the SAME opportunities.

    Each event has unit weight split over distinct contract/model observations.
    The policy earns its selected-side signed CLV (pp) when included and zero
    contribution on an abstention. This is an exposure/coverage comparison,
    never a return or causal lift. Uncertainty resamples whole Pacific slates.
    """
    rows=list(rows)
    out=dict(status="NO_EVALUABLE_FILTER",source_rows=len(rows),verified_clv_rows=0,
             feature_evaluable_rows=0,selected_rows=0,abstained_rows=0,matched_events=0,slates=0,
             sports=0,protocol_sha256=None,filtered_clv_pp=None,unfiltered_clv_pp=None,
             difference_pp=None,interval95=None,qualification="DIAGNOSTIC_ONLY",reasons={},
             uncertainty="95% percentile exponential-multiplier bootstrap over whole Pacific slates; repeated teams or serial dependence may invalidate these descriptive intervals. No power or causal inference.",
             endpoint="event-weighted filter minus unfiltered signed CLV pp per opportunity; abstention contributes zero; not realized return")
    reasons=Counter()
    try:
        reg,p=protocol();out["protocol_sha256"]=reg
    except (KeyError,TypeError,ValueError,OSError) as exc:
        reg,p=None,None;reasons[str(exc)]+=1
    events=defaultdict(list);seen=set()
    for r in rows:
        if (r.get("clv_status")!="ADMITTED" or r.get("clv_basis")!=clv.BASIS or
            r.get("clv_receipt_sha256") not in clv.REVIEWED_CLV_EVIDENCE or
            r.get("clv_close_source")!="OPERATOR_TRUE_CLOSE"):
            reasons["AUTHENTICATED_CLV_REQUIRED"]+=1;continue
        out["verified_clv_rows"]+=1
        f=feature_columns(r)
        selected=f["feature_filter_selected"]
        if reg is None or type(selected) is not bool or f["feature_filter_protocol_sha256"]!=reg:
            reasons[f["feature_audit_reason"]]+=1;continue
        try:
            # Only read the closing outcome AFTER the pre-cutoff decision has been made.
            po,pc=D.finite(r["p_open"]),D.finite(r["p_close"])
            check(0<min(po,pc)<=max(po,pc)<1,"VALID_MATCHED_PROBABILITIES_REQUIRED")
            event=(r["sport"],r["event_id"]);k=(*event,r["model"],r["contract_id"])
            D.source_hash(r["contract_id"])
            check(k not in seen,"DUPLICATE_MATCHED_EVENT_MODEL_CONTRACT")
            slate=r["slate"]
            check(D.stamp(r["start"]).astimezone(clv.PACIFIC).date().isoformat()==slate,"PACIFIC_SLATE_REQUIRED")
            dates={x[0] for x in events[event]}
            check(not dates or dates=={slate},"EVENT_SLATE_CONFLICT")
        except (KeyError,TypeError,ValueError) as exc:
            reasons[str(exc)]+=1
            out.update(status="INVALID_EVALUATION_PANEL",reasons=dict(reasons));return out
        seen.add(k)
        baseline=100*(pc-po)
        events[event].append((slate,baseline if selected else 0.,baseline))
        out["feature_evaluable_rows"]+=1
        out["selected_rows"]+=int(selected);out["abstained_rows"]+=int(not selected)
    blocks=defaultdict(list)
    for _,vals in sorted(events.items()):
        blocks[vals[0][0]].append(np.mean([(a,b) for _,a,b in vals],axis=0))
    out.update(matched_events=len(events),sports=len({s for s,_ in events}),slates=len(blocks),reasons=dict(reasons))
    if not events: return out
    if (out["sports"]<p["min_sports"] or out["slates"]<p["min_slates"] or
        not out["selected_rows"] or not out["abstained_rows"]):
        out["status"]="INSUFFICIENT_MATCHED_FILTER_COVERAGE";return out
    sums=np.array([np.sum(vals,axis=0) for _,vals in sorted(blocks.items())])
    counts=np.array([len(vals) for _,vals in sorted(blocks.items())])
    a,b=sums.sum(axis=0)/counts.sum()
    out.update(status="DESCRIPTIVE_MATCHED_FILTER_COMPARISON",filtered_clv_pp=float(a),
               unfiltered_clv_pp=float(b),difference_pp=float(a-b))
    rng=np.random.default_rng(p["seed"])
    g=sums[:,0]-sums[:,1]
    boot=[]
    for _ in range(20):
        w=rng.exponential(size=(50,len(counts)));boot.extend((w@g)/(w@counts))
    if np.ptp(boot)>1e-12:
        out["interval95"]=np.quantile(boot,[.025,.975]).tolist()
    return out
