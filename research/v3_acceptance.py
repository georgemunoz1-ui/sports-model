"""Pure research acceptance helpers; not production, registration, or betting gates.

Inputs are externally validated paired metrics. These helpers cannot authenticate evidence;
callers must retain proof, exact contract, prespecified comparison and immutable hashes.
No fitting, forecasting or simulation occurs here.
"""
import math

def _number(x):
    return type(x) in (int,float) and math.isfinite(x)

def location_gate(n, bias, mae_delta, rmse_delta, evidence_verified=False):
    if evidence_verified is not True or type(n) is not int or n<200 or not all(map(_number,(bias,mae_delta,rmse_delta))):
        return "BLOCKED"
    return "PASS" if abs(bias)<=1.5 and mae_delta<0 and rmse_delta<0 else "STATUS_LOCATION_REBUILD_REQUIRED"

def e03_route(coverage, crps_pass, z_nll_pass, location_pass, fresh_oot, evidence_verified=False):
    if evidence_verified is not True or location_pass is not True or fresh_oot is not True or not _number(coverage) or not 0<=coverage<=1:
        return "BLOCKED"
    if crps_pass is not True or z_nll_pass is not True:
        return "HOLD_E03_SCORE_FAILURE"
    if coverage<.75 or coverage>.85:
        return "E04_FROZEN_SCALE_RESEARCH"
    if .76<=coverage<=.84:
        return "PASS_E03_RESEARCH"
    return "HOLD_REVIEW_COVERAGE_BAND"

def e04_gate(coverage, crps_delta, interval_score_delta, brier_delta, scale_frozen=False, evidence_verified=False):
    if evidence_verified is not True or scale_frozen is not True or not all(map(_number,(coverage,crps_delta,interval_score_delta,brier_delta))) or not 0<=coverage<=1:
        return "BLOCKED"
    if .76<=coverage<=.84 and crps_delta<=.005 and interval_score_delta<=.005 and brier_delta<.002:
        return "PASS_E04_RESEARCH"
    return "ABORT_E03_E04_RETAIN_ACCEPTED_E02_HOMOSCEDASTIC_RESEARCH_CONTROL_ESCALATE_E05_E09"

def practical_gate(product, delta, ci_upper, logloss_delta, calibration_non_degraded, common_event_verified=False, clustered_multiplicity_verified=False):
    threshold={"winner_binary":-.002,"spread_class_sum":-.003,"total_class_sum":-.003}.get(product)
    if threshold is None or common_event_verified is not True or clustered_multiplicity_verified is not True or not all(map(_number,(delta,ci_upper,logloss_delta))) or ci_upper<delta:
        return "BLOCKED"
    return "PASS_STATISTICAL_RESEARCH_GATE" if delta<=threshold and ci_upper<0 and logloss_delta<0 and calibration_non_degraded is True else "HOLD"

def phase_gate(phase_counts, unique_n, calendar_preregistered=False):
    if calendar_preregistered is not True or type(unique_n) is not int or unique_n<=0 or not isinstance(phase_counts,dict) or any(type(n) is not int or n<0 for n in phase_counts.values()) or sum(phase_counts.values())!=unique_n:
        return "BLOCKED"
    return "PASS_PHASE_GATE" if sum(n/unique_n>=.30 for n in phase_counts.values())>=2 else "CONDITIONAL_SHADOW_ONLY"

def minor_upper_95(n,k):
    """Exact one-sided binomial upper for k=0 or k=1; no dependence claim."""
    if type(n) is not int or n<2 or type(k) is not int or k not in (0,1):
        raise ValueError("COUNTS")
    if k==0:
        return -math.expm1(math.log(.05)/n)
    lo,hi=0.,1.
    for _ in range(90):
        p=(lo+hi)/2
        # P(X <= 1) = (1-p)^n + n*p*(1-p)^(n-1).
        cdf=(1-p)**(n-1)*(1+(n-1)*p)
        if cdf>.05: lo=p
        else: hi=p
    return hi

def grounding_gate(n, critical_counts, minor, independence_or_conservative_bound_verified=False, conservative_upper=None):
    if type(n) is not int or n<300 or not isinstance(critical_counts,dict) or set(critical_counts)!={"WRONG_PLAYER","WRONG_TEAM","FALSE_CLEAR_MANDATORY_STRATUM_C","TEMPORAL_LEAKAGE"} or any(type(k) is not int or k<0 or k>n for k in critical_counts.values()) or type(minor) is not int or not 0<=minor<=n:
        return "BLOCKED"
    if any(critical_counts.values()) or minor>1 or minor/n>1/300:
        return "HOLD_EXTRACTION_SAFETY"
    if independence_or_conservative_bound_verified is not True:
        return "BLOCKED_DEPENDENCE_NOT_VERIFIED"
    if conservative_upper is not None and (not _number(conservative_upper) or not 0<=conservative_upper<=1):
        return "BLOCKED"
    upper=max(minor_upper_95(n,minor),conservative_upper or 0)
    return "PASS_GROUNDING_ONLY" if upper<=.01 else "HOLD_MORE_GROUNDING_EVIDENCE"

def market_refit_required(fitted_identity, current_identity, scale_accepted=False, tail_disposition_accepted=False, calibration_disjoint_verified=False, quote_verified=False):
    keys={"native_parent_sha256","conditional_scale_sha256","tail_law_sha256","settlement","information_set"}
    def valid(x):
        return isinstance(x,dict) and set(x)==keys and all(isinstance(v,str) and v for v in x.values()) and all(len(x[k])==64 and all(c in "0123456789abcdef" for c in x[k]) for k in keys if k.endswith("sha256"))
    if scale_accepted is not True or tail_disposition_accepted is not True:
        return "BLOCKED_SCALE_TAIL"
    if not valid(current_identity):
        return "BLOCKED_IDENTITY"
    if not valid(fitted_identity) or fitted_identity!=current_identity:
        return "REFIT_AND_REVALIDATE_MKT02A_B"
    if calibration_disjoint_verified is not True or quote_verified is not True:
        return "BLOCKED_CALIBRATION_OR_QUOTE"
    return "IDENTITY_GATE_PASS_ONLY"
