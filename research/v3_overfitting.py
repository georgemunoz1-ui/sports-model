"""Research-only structural overfitting guards, not source authentication.

No model fitting, forecasting, registry writes or production admission. The caller
must independently verify bytes, producer/registry clocks and model lineage.
Passing structural checks does not establish that a caller's dates are true.
"""
from datetime import date, datetime, time, timedelta
import hashlib
import json
import math
from zoneinfo import ZoneInfo
from research.v3_acceptance import practical_gate

PT = ZoneInfo("America/Los_Angeles")
ROLES = {"NATIVE", "EXPERIMENTAL", "HISTORICAL_REFERENCE", "EXTERNAL", "ENSEMBLE"}
DIAGNOSTIC_SLATES = {"2026-12-06", "2026-12-10", "2026-12-11"}
MIN_ENSEMBLE_EVENTS = 400
MIN_ENSEMBLE_SLATES = 40
MIN_BOOTSTRAP = 2000
IDENTITY_FIELDS = ("code_sha256", "fit_sha256", "feature_sha256", "calibration_sha256")
PRODUCTS = {"winner_binary", "spread_class_sum", "total_class_sum"}

def require(ok, message):
    if not ok:
        raise ValueError(message)

def hash_ok(v):
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)

def text_ok(v):
    return isinstance(v, str) and bool(v.strip())

def number(v):
    return type(v) in (int, float) and math.isfinite(v)

def digest(v):
    return hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()

def clock(v):
    require(isinstance(v, str), "CLOCK_REQUIRED")
    try:
        t = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError as e:
        raise ValueError("CLOCK_INVALID") from e
    require(t.utcoffset() is not None, "CLOCK_NAIVE")
    return t

def day(v):
    require(isinstance(v, str), "DATE_REQUIRED")
    d = date.fromisoformat(v)
    require(d.isoformat() == v, "DATE_NOT_CANONICAL")
    return d

def midnight(d):
    return datetime.combine(d, time.min, PT)

def event_rows(rows, league, allow_reconstructed):
    require(isinstance(rows, list) and rows, "EMPTY_FOLD_PARTITION")
    by_id = {}
    for r in rows:
        eid = r["event_id"]
        require(text_ok(eid) and eid not in by_id and r["league"] == league, "EVENT_ID_OR_LEAGUE")
        start, cut, available = map(clock, (r["start_utc"], r["forecast_cutoff_utc"], r["result_available_utc"]))
        require(cut < start <= available, "EVENT_CHRONOLOGY")
        require(r["slate"] == start.astimezone(PT).date().isoformat(), "PACIFIC_SLATE")
        require(r["clock_basis"] == "AUTHENTICATED" or
                (allow_reconstructed and r["clock_basis"] == "RECONSTRUCTED_ASSUMPTION"), "CLOCK_BASIS")
        require(hash_ok(r["forecast_sha256"]) and hash_ok(r["result_source_sha256"]), "SOURCE_DIGEST")
        by_id[eid] = r
    return by_id

def pair_order(left, right):
    require(not set(left) & set(right), "PARTITION_EVENT_OVERLAP")
    a = {r["slate"] for r in left.values()}
    b = {r["slate"] for r in right.values()}
    require(max(a) < min(b), "PARTITION_SLATE_ORDER")
    require(max(clock(r["result_available_utc"]) for r in left.values()) <
            min(clock(r["forecast_cutoff_utc"]) for r in right.values()), "LABEL_AFTER_NEXT_CUTOFF")

def walk_forward_guard(folds, *, league, candidate_hashes, confirmation_start, allow_reconstructed=False):
    """Audit nested split membership/order, not estimator execution or clock truth.

    Earlier development evaluation events may enter subsequent development
    training only after their result availability; outer evaluation slates
    cannot be scored twice in the same study. No confirmation labels accepted.
    """
    require(text_ok(league) and type(allow_reconstructed) is bool, "LEAGUE_OR_REGIME")
    require(isinstance(candidate_hashes, list) and candidate_hashes and
            all(hash_ok(x) for x in candidate_hashes) and len(set(candidate_hashes)) == len(candidate_hashes),
            "CANDIDATE_GRID")
    boundary = midnight(day(confirmation_start))
    require(isinstance(folds, list) and folds, "NO_FOLDS")
    evaluated, evaluated_slates, fold_ids, seen = set(), set(), set(), {}
    prior_last = None
    n_inner = 0
    for f in folds:
        require(text_ok(f["fold_id"]) and f["fold_id"] not in fold_ids, "FOLD_ID")
        fold_ids.add(f["fold_id"])
        require(f["selected_candidate_sha256"] in candidate_hashes, "UNDECLARED_CANDIDATE")
        train, cal, ev = (event_rows(f[k], league, allow_reconstructed) for k in ("train","calibration","evaluation"))
        pair_order(train, cal); pair_order(cal, ev); pair_order(train, ev)
        for part in (train, cal, ev):
            for eid, r in part.items():
                require(clock(r["result_available_utc"]) < boundary, "CONFIRMATION_CONTAMINATION")
                require(eid not in seen or seen[eid] == r, "EVENT_METADATA_DRIFT")
                seen[eid] = r
        slates = {r["slate"] for r in ev.values()}
        require(not (evaluated & set(ev)) and not (evaluated_slates & slates), "OUTER_EVALUATION_REUSE")
        require(prior_last is None or prior_last < min(slates), "OUTER_FOLD_ORDER")
        evaluated.update(ev); evaluated_slates.update(slates); prior_last = max(slates)
        inner = f["inner_folds"]
        require(isinstance(inner, list) and (len(candidate_hashes)==1 or bool(inner)), "NESTED_TUNING_REQUIRED")
        inner_seen = set(); inner_slates = set(); inner_ids = set()
        for nested in inner:
            require(text_ok(nested["fold_id"]) and nested["fold_id"] not in inner_ids, "INNER_FOLD_ID")
            inner_ids.add(nested["fold_id"])
            left = event_rows(nested["train"], league, allow_reconstructed)
            right = event_rows(nested["validation"], league, allow_reconstructed)
            pair_order(left, right)
            for part in (left,right):
                require(all(e in train and train[e] == r for e,r in part.items()), "INNER_OUTSIDE_OUTER_TRAIN")
            vslates={r["slate"] for r in right.values()}
            require(not (set(right)&inner_seen) and not(vslates&inner_slates), "INNER_VALIDATION_REUSE")
            inner_seen.update(right);inner_slates.update(vslates);n_inner += 1
    return {"status":"PASS_STRUCTURE_DEVELOPMENT_ONLY","outer_folds":len(folds),
            "inner_folds":n_inner,"unique_evaluation_events":len(evaluated),
            "unique_evaluation_slates":len(evaluated_slates),
            "reconstructed_rows_present":any(r["clock_basis"]=="RECONSTRUCTED_ASSUMPTION" for r in seen.values()),
            "authentication_performed":False,"production_admission":False}

def protocol_guard(p):
    require(text_ok(p["study_id"]) and text_ok(p["league"]) and p["product"] in PRODUCTS and text_ok(p["settlement"]), "STUDY_SCOPE")
    first,last=day(p["confirmation_start"]),day(p["confirmation_end"])
    require(first<=last and clock(p["frozen_at_utc"])<midnight(first), "LATE_PROTOCOL_FREEZE")
    inspected=p["inspected_slates"]
    require(isinstance(inspected,list) and len(set(inspected))==len(inspected), "INSPECTED_SLATE_INVENTORY")
    prohibited=DIAGNOSTIC_SLATES | set(inspected)
    require(not any(first<=day(x)<=last for x in prohibited), "INSPECTED_CONFIRMATION_WINDOW")
    require(type(p["lead_seconds"]) is int and p["lead_seconds"]>0, "CUTOFF_RULE")
    require(hash_ok(p["selection_rule_sha256"]) and hash_ok(p["source_policy_sha256"]) and
            hash_ok(p["cohort_policy_sha256"]) and hash_ok(p["metric_family_sha256"]), "POLICY_BINDING")
    require(p["multiplicity"] in ("HOLM_FWER_0.05","PRESPECIFIED_ALTERNATIVE") and
            type(p["bootstrap_replicates"]) is int and p["bootstrap_replicates"]>=MIN_BOOTSTRAP,
            "INFERENCE_POLICY")
    require(p["confirmation_fixed"] is True and p["optional_stopping"] is False and p["retune_confirmation"] is False, "WINDOW_POLICY")
    models=p["models"]
    require(isinstance(models,list) and models, "MODEL_CENSUS")
    ids=set()
    for m in models:
        require(text_ok(m["model_id"]) and m["model_id"] not in ids and m["role"] in ROLES, "MODEL_ID_OR_ROLE")
        require(all(hash_ok(m[k]) for k in IDENTITY_FIELDS), "MODEL_HASH")
        ids.add(m["model_id"])
    return digest(p)

def snapshot_guard(protocol, rows, *, expected_membership):
    """Validate one snapshot per preregistered event/model/product.

    Expected membership is from a separately verified dated census; this
    function cannot establish it. Each row must be read back from a real
    immutable archive/registry by a separate verifier. No registry writes.
    """
    protocol_sha=protocol_guard(protocol)
    require(isinstance(expected_membership,list) and expected_membership,"MISSING_EXPECTED_CENSUS")
    expect=set()
    for m in expected_membership:
        key=(m["event_id"],m["model_id"],m["product"])
        require(all(text_ok(v) for v in key) and key not in expect and key[2]==protocol["product"],"EXPECTED_CENSUS")
        expect.add(key)
    models={m["model_id"]:m for m in protocol["models"]}
    seen=set()
    require(isinstance(rows,list),"ROW_LIST")
    for r in rows:
        key=(r["event_id"],r["model_id"],r["product"])
        require(key in expect and key not in seen,"UNEXPECTED_OR_DUPLICATE_SNAPSHOT")
        seen.add(key)
        require(r["model_id"] in models and r["league"]==protocol["league"] and r["settlement"]==protocol["settlement"],"SCOPE_MISMATCH")
        m=models[r["model_id"]]
        require(r["role"]==m["role"] and all(r[k]==m[k] for k in IDENTITY_FIELDS),"FROZEN_MODEL_DRIFT")
        require(r["protocol_sha256"]==protocol_sha and all(hash_ok(r[k]) for k in
            ("forecast_sha256","artifact_sha256","registration_receipt_sha256","input_snapshot_sha256")),"RECEIPT_BINDING")
        start,cut,writer,artifact,reg=map(clock,(r["start_utc"],r["forecast_cutoff_utc"],r["writer_utc"],r["artifact_created_utc"],r["registered_at_utc"]))
        slate=start.astimezone(PT).date()
        require(r["slate"]==slate.isoformat() and day(protocol["confirmation_start"])<=slate<=day(protocol["confirmation_end"]),"WINDOW_OR_SLATE")
        require(clock(protocol["frozen_at_utc"])<cut==start-timedelta(seconds=protocol["lead_seconds"])
                and cut<=writer<=artifact<=reg<start,"SNAPSHOT_CLOCK")
        require(r["clock_basis"]=="AUTHENTICATED","RECONSTRUCTED_CONFIRMATION_REFUSED")
        require(r.get("result") is None and r.get("observed_outcome") is None,"OUTCOME_IN_ENROLLMENT")
        sources=r["sources"]
        require(isinstance(sources,list) and sources,"SOURCE_CENSUS")
        for s in sources:
            require(hash_ok(s["sha256"]) and clock(s["captured_at_utc"])<=cut,"SOURCE_AFTER_CUTOFF")
            if r["role"] in ("EXTERNAL","ENSEMBLE") or s.get("role") in ("EXTERNAL","MARKET"):
                require(s["clock_basis"]=="PROVIDER_OBSERVED" and
                        clock(s["provider_observed_at_utc"])<=clock(s["captured_at_utc"]),"EXTERNAL_OBSERVATION_REQUIRED")
            if s.get("role")=="MARKET":
                q=s["contract"]
                require(all(text_ok(q[k]) for k in ("book","side","settlement","period")) and
                        q["settlement"]==r["settlement"] and q["product"]==r["product"] and
                        (q["line"] is None if r["product"]=="winner_binary" else number(q["line"])) and
                        number(q["decimal_odds"]) and q["decimal_odds"]>1,"QUOTE_CONTRACT")
    require(seen==expect,"MISSING_ENROLLED_ROWS")
    return {"status":"PASS_STRUCTURE_NOT_AUTHENTICATION","rows":len(rows),
            "protocol_sha256":protocol_sha,"unique_events":len({e for e,_,_ in seen}),
            "authentication_performed":False,"canonical_registration_created":False}

def ensemble_activation_guard(*, weights, product, paired, protocol, evidence_verified=False):
    """Necessary research activation check, not fitting or production admission.

    Externally verified common-event metrics and cohort/clock/lineage receipts
    are prerequisites. Comparing only to a weak constituent cannot pass.
    """
    if evidence_verified is not True:
        return "BLOCKED_UNVERIFIED_EVIDENCE"
    if not isinstance(weights,list) or len(weights)!=2 or any(not number(w) or w<0 for w in weights) or not math.isclose(sum(weights),1.,abs_tol=1e-12,rel_tol=0):
        return "BLOCKED_INVALID_WEIGHTS"
    if weights[1]==0:
        return "NATIVE_ONLY_NO_EXTERNAL_ACTIVATION"
    if product not in PRODUCTS or not isinstance(protocol,dict) or not isinstance(paired,dict):
        return "BLOCKED_SCOPE"
    required=("nested_oot_verified","frozen_confirmation_verified","external_pregame_clock_verified","subgroup_noninferiority_verified","multiplicity_verified")
    if not all(paired.get(k) is True for k in required):
        return "BLOCKED_VALIDATION_CONTRACT"
    n=paired.get("unique_events");s=paired.get("unique_slates");eff=paired.get("effective_events")
    minimum=protocol.get("min_effective_events")
    if (type(n) is not int or type(s) is not int or not 0<s<=n or
        not number(eff) or not 0<eff<=n or not number(minimum) or minimum<=0 or
        not hash_ok(protocol.get("power_plan_sha256")) or not hash_ok(paired.get("effective_n_method_sha256"))):
        return "BLOCKED_SAMPLE_EVIDENCE"
    if n<MIN_ENSEMBLE_EVENTS or s<MIN_ENSEMBLE_SLATES or eff<minimum:
        return "INSUFFICIENT_SAMPLE"
    cohort=paired.get("common_cohort_sha256")
    if not hash_ok(cohort):
        return "BLOCKED_COHORT"
    for key in ("versus_native","versus_external"):
        m=paired.get(key)
        if not isinstance(m,dict) or m.get("common_cohort_sha256")!=cohort:
            return "BLOCKED_COHORT"
        if practical_gate(product,m.get("brier_delta"),m.get("ci_upper"),m.get("logloss_delta"),
                          m.get("calibration_non_degraded"),True,True)!="PASS_STATISTICAL_RESEARCH_GATE":
            return "HOLD_NO_DUAL_BENCHMARK_IMPROVEMENT"
    return "PASS_ENSEMBLE_RESEARCH_GATE_ONLY"
