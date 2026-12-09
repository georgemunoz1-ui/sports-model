"""Read-only CBB incumbent location diagnostics on the immutable C0 paired archive."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import mean, median, pstdev
from zipfile import ZipFile

SOURCE_SHA = "dc567ce67bed590ded57107b06b9b7553e5379b3e82d91c29634dc2e13680002"
OFFSET = 1.282
EXPECTED_N = 5058
EXPECTED_SLATES = 130
EXPECTED_MAE = 9.510048759532584
EXPECTED_BIAS = 1.2822770758020203
EXPECTED_C0_MAE = 9.76092598593768
FIT_LAST = "2025-12-29"
EVAL_FIRST = "2026-01-01"

def cluster_se(rows, values):
    n = len(rows)
    if not n:
        return None
    center = mean(values)
    g = defaultdict(float)
    for r, x in zip(rows, values):
        g[r["date"]] += x - center
    k = len(g)
    if k < 2:
        return None
    return math.sqrt(k/(k-1)*sum(v*v for v in g.values())/n**2)

def metrics(rows, correction):
    if not rows:
        return None
    raw = [r["base_margin"]-r["actual"] for r in rows]
    adjusted = [x-correction for x in raw]
    delta = [abs(b)-abs(a) for a,b in zip(raw,adjusted)]
    se = cluster_se(rows,delta)
    center = mean(delta)
    bias_se = cluster_se(rows,raw)
    return dict(n=len(rows),slates=len({r["date"] for r in rows}),
        correction_subtracted=correction,
        incumbent_mae=mean(map(abs,raw)),corrected_mae=mean(map(abs,adjusted)),
        incumbent_signed_error=mean(raw),corrected_signed_error=mean(adjusted),
        incumbent_median_error=median(raw),residual_population_sd=pstdev(raw),
        incumbent_rmse=math.sqrt(mean(x*x for x in raw)),
        corrected_rmse=math.sqrt(mean(x*x for x in adjusted)),
        mae_delta_corrected_minus_incumbent=center,delta_cluster_se=se,
        delta_descriptive_95=[center-1.96*se,center+1.96*se] if se is not None else None,
        incumbent_bias_cluster_se=bias_se,
        improved_games=sum(d< -1e-12 for d in delta),worsened_games=sum(d>1e-12 for d in delta),
        equal_games=sum(abs(d)<=1e-12 for d in delta),
        first_date=min(r["date"] for r in rows),last_date=max(r["date"] for r in rows))

def read_source(path):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != SOURCE_SHA:
        raise ValueError("SOURCE_ARTIFACT_DIGEST_MISMATCH")
    with ZipFile(path) as z:
        names=[n for n in z.namelist() if n.split("/")[-1]=="paired.json"]
        if len(names)!=1:
            raise ValueError("PAIRED_MEMBER_IDENTITY")
        data=z.read(names[0])
    rows=json.loads(data)
    if len(rows)!=EXPECTED_N or len({r["event_id"] for r in rows})!=EXPECTED_N or len({r["date"] for r in rows})!=EXPECTED_SLATES:
        raise ValueError("PAIRED_POPULATION_MISMATCH")
    for r in rows:
        if r["season"]!="2025-26" or r["reason"] is not None or not all(math.isfinite(r[k]) for k in ("actual","base_margin","candidate_margin")):
            raise ValueError("PAIRED_ROW_INVALID")
    a=metrics(rows,0)
    if not math.isclose(a["incumbent_mae"],EXPECTED_MAE,abs_tol=1e-10,rel_tol=0) or not math.isclose(a["incumbent_signed_error"],EXPECTED_BIAS,abs_tol=1e-10,rel_tol=0) or not math.isclose(mean(abs(r["candidate_margin"]-r["actual"]) for r in rows),EXPECTED_C0_MAE,abs_tol=1e-10,rel_tol=0):
        raise ValueError("ORIGINAL_SCORECARD_MISMATCH")
    return rows,sha256(data).hexdigest()

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=False)
    rows,digest=read_source(a.source)
    retrospective=metrics(rows,OFFSET)
    early=[r for r in rows if r["date"]<=FIT_LAST]
    later=[r for r in rows if r["date"]>=EVAL_FIRST]
    if not early or not later:
        raise ValueError("CHRONOLOGICAL_SPLIT_EMPTY")
    earlier_offset=mean(r["base_margin"]-r["actual"] for r in early)
    result=dict(schema="cbb.incumbent_location_diagnostic.v1",source_run=48237088278,source_artifact=16252163813,
        source_archive_sha256=SOURCE_SHA,paired_member_sha256=digest,scope="REUSED_HISTORICAL_DIAGNOSTIC",
        candidate="INCUMBENT_MINUS_FIXED_1_282",model_id="cbb.men.d1.opponent_adjusted_score_residual.v1.research",
        source_availability_verified=False,prospective_eligible=False,promotion_eligible=False,action_authority=False,official_units=0,
        fixed_exposed_cohort=retrospective,
        c0_context=dict(mae=EXPECTED_C0_MAE,signed_error=mean(r["candidate_margin"]-r["actual"] for r in rows),residual_population_sd=pstdev(r["candidate_margin"]-r["actual"] for r in rows),rmse=math.sqrt(mean((r["candidate_margin"]-r["actual"])**2 for r in rows))),
        prior_only_diagnostic=dict(fit_last_date=FIT_LAST,evaluation_first_date=EVAL_FIRST,embargo_rows=len(rows)-len(early)-len(later),fit_n=len(early),fit_slates=len({r["date"] for r in early}),fit_mean_error=earlier_offset,evaluation=metrics(later,earlier_offset),scope="DATE_SPLIT_REUSED_EXPOSED_SEASON_NOT_PROSPECTIVE"),
        venue_diagnostics={str(v):metrics([r for r in rows if r["venue"]==v],OFFSET) for v in (0,1)},
        limitations=["Offset 1.282 selected from same exposed cohort; no held-out or deployable claim.","Mean error minimizes squared error after centering, not necessarily MAE; MAE-optimal constant is median residual.","Chronological split is separately declared diagnostic, already exposed historical cohort; original data availability not authenticated.","Point-margin only; no recalculation of original winner, ATS, total or distribution law."])
    output=a.output/"summary.json"
    output.write_text(json.dumps(result,sort_keys=True,indent=2,allow_nan=False)+"\n")
    (a.output/"paired-correction.json").write_text(json.dumps([dict(event_id=r["event_id"],date=r["date"],actual=r["actual"],incumbent_margin=r["base_margin"],corrected_margin=r["base_margin"]-OFFSET,venue=r["venue"]) for r in rows],sort_keys=True,allow_nan=False)+"\n")
    print("BIAS_DIAGNOSTIC_SUMMARY "+json.dumps(result,sort_keys=True,allow_nan=False))

if __name__=="__main__":
    main()
