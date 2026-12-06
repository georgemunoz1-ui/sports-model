"""One long research table and one price-movement fit. Never write to a forecast registry."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import csv
import json
import math
import numpy as np

from pipelines.cards.cross_sport_snapshot import DISPLAY_COHORT

SPORTS = ("NFL","CFB","NBA","WNBA","MLB","NHL","MLS","CBB")
MARKETS = ("moneyline","spread","total")


def blank(x):
    return x is None or x == ""


def probability(x):
    if blank(x) or isinstance(x, bool):
        return None
    x = float(x)
    if not math.isfinite(x) or not 0 <= x <= 1:
        raise ValueError("probability outside [0,1]")
    return x


def _binary(p,y):
    return (p-y)**2, -math.log(p if y else 1-p) if (p if y else 1-p)>0 else math.inf


def _slope(pairs):
    """Descriptive logistic recalibration, no clipping or finite stand-in for separation."""
    if len(pairs)<30 or any(p in (0,1) for p,_ in pairs) or len({y for _,y in pairs})<2:
        return None
    x=np.array([math.log(p/(1-p)) for p,_ in pairs]); y=np.array([y for _,y in pairs])
    if np.ptp(x)<1e-10 or max(x[y==0])<=min(x[y==1]) or max(x[y==1])<=min(x[y==0]):
        return None
    X=np.column_stack((np.ones(len(x)),x)); beta=np.array([0.,1.])
    for _ in range(40):
        z=X@beta
        p=np.exp(-np.logaddexp(0.,-z))
        info=X.T@((p*(1-p))[:,None]*X)
        if np.linalg.cond(info)>1e10:return None
        step=np.linalg.solve(info, X.T@(y-p)); beta+=step
        if np.max(np.abs(step))<1e-8:return float(beta[1])
    return None


def emit_csv(path,rows,fields=()):
    fields=list(dict.fromkeys([*fields,*sorted({k for r in rows for k in r})]))
    with path.open("x",newline="",encoding="utf8") as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator="\n"); w.writeheader()
        for r in rows:
            w.writerow({k:json.dumps(v,separators=(",",":"),sort_keys=True,allow_nan=False)
                        if isinstance(v,(dict,list,tuple)) else v for k,v in r.items()})


def admitted(r):
    from pipelines.cards.cross_sport_clv_dataset import BASIS
    return r.get("clv_status")=="ADMITTED" and r.get("clv_basis")==BASIS


def _norm(r):
    """Shared names do not change the producing cohort or authenticate its evidence."""
    r=dict(r)
    r["sport"]=str(r.get("sport") or "").upper()
    r.setdefault("league",r["sport"])
    r["market"]={"margin":"spread","ML":"moneyline"}.get(r.get("market"),r.get("market"))
    r.setdefault("model_id",r.get("model"))
    r.setdefault("model_version",r.get("model"))  # exact versioned producer ID if present
    r.setdefault("game_id",r.get("event_id"))
    r.setdefault("cutoff_ts",r.get("clv_cutoff") or r.get("cutoff") or r.get("diagnostic_cutoff"))
    r.setdefault("season",r.get("clv_season"))  # a calendar date alone cannot define a sport's season
    r.setdefault("push_flag",None)
    # Source-only records, supplied offers, a CLV match or a tied moneyline
    # cannot supply these event flags. No operator H5 settlement is consumed.
    if not _nfl_recorded_push_scope(r, r["market"]):
        r.update(push_recorded=None,push_recorded_basis=None)
    r["push_verified"]=None
    r.setdefault("final_margin",None); r.setdefault("final_total",None)
    r.setdefault("line_at_cutoff",r.get("clv_selected_line") if admitted(r) else None)
    r.setdefault("line_at_close",r.get("clv_selected_line") if admitted(r) else None)
    r.setdefault("draw_artifact_verified",None)
    r.setdefault("steam_flag",None); r.setdefault("rlm_flag",None)
    r.setdefault("movement_dir",None)
    r.setdefault("feature_lineage_status","UNKNOWN_NOT_VERIFIED")
    r.setdefault("p_novig_cutoff",None); r.setdefault("p_novig_close",None)
    r.setdefault("p_frozen_selected",None); r.setdefault("model_minus_close_pp",None)
    r.setdefault("model_minus_cutoff_pp",None); r.setdefault("clv_pp",None)
    r.setdefault("close_source",r.get("clv_close_source") or "MISSING")
    r.setdefault("clv_status","EXCLUDED")
    r.setdefault("clv_reasons",["ORIGINAL_SELECTION_AND_AUTHENTICATED_ENTRY_CLOSE_PAIR_REQUIRED"])
    if r.get("status")=="ADMITTED" and r.get("p_market") is not None:
        # v1 home-side reference; never assume the model selected home.
        r["home_p_novig_cutoff"]=probability(r["p_market"])
    if r["clv_status"]=="ADMITTED" and not admitted(r):
        r.update(clv_status="EXCLUDED",clv_reasons=["UNSUPPORTED_OR_MISSING_AUTHENTICATED_CLV_BASIS"],clv_pp=None)
    if admitted(r):
        a,b,m=map(probability,(r["p_open"],r["p_close"],r["clv_model_p_decisive"]))
        r.update(p_novig_cutoff=a,p_novig_close=b,p_frozen_selected=m,
                 clv_pp=100*(b-a),model_minus_cutoff_pp=100*(m-a),model_minus_close_pp=100*(m-b),
                 movement_dir="SHORTENED" if b>a else "LENGTHENED" if b<a else "UNCHANGED")
    r["close_source"]=str(r["close_source"] or "MISSING").upper()
    return r


def normalized_native(rows):
    out=[]
    for raw in rows:
        r=_norm(raw)
        if r.get("status")=="ADMITTED":
            r.update(evidence_cohort="AUTHENTICATED_CUTOFF_WINNER", reference_p_model=r.get("p_model"),
                     reference_p_market=r.get("p_market"),reference_outcome=r.get("outcome"))
        elif r.get("diagnostic_status")=="ADMITTED":
            r.update(evidence_cohort="RETAINED_PREGAME_SNAPSHOT", reference_p_model=r.get("diagnostic_p_model"),
                     reference_p_market=r.get("diagnostic_p_market"),reference_outcome=r.get("diagnostic_outcome"))
        elif r.get("snapshot_comparison_status")==DISPLAY_COHORT:
            r.update(evidence_cohort=DISPLAY_COHORT, reference_p_model=None,
                     reference_p_market=None, reference_outcome=None)
        else:r["evidence_cohort"]="SOURCE_INVENTORY_ONLY"
        out.append(r)
    return out


def public_rows(rows):
    out=[]
    for src in rows:
        r=dict(src)
        # Publisher consensus is a retrospective market reference; never label it an entry or same-book close.
        r.update(evidence_cohort="PUBLISHER_CONSENSUS_ONLY",side="HOME",close_source="CONSENSUS_RESEARCH",
                 p_novig_close=src["p_market"],p_market=None,reference_p_market=src["p_market"],
                 p_model=None,reference_p_model=None)
        result=r.get("outcome")
        r["reference_outcome"]=(int(result=="HOME") if result in ("HOME","AWAY") and r.get("target")=="BINARY_DECISIVE" else None)
        if result=="DRAW":r["push_flag"]=None  # a 1X2 draw is a settled category
        out.append(_norm(r))
    return out


def _nfl_recorded_push_scope(row, market):
    from pipelines.cards.nfl_historical_benchmark import COHORT, MODEL, OOF_SHA, SCHEDULE_SHA
    return (market in ("spread","total") and row.get("market")==market and row.get("sport")=="NFL"
            and row.get("evidence_cohort")==COHORT and row.get("model_id")==MODEL
            and row.get("source_sha256")==SCHEDULE_SHA and row.get("forecast_source_sha256")==OOF_SHA)


def _source_counts(rows, market):
    """Retrospective source arithmetic, never evidence of operator settlement."""
    final_diffs=[]; line_diffs=[]; raw_reported_pushes=0; raw_grade_n=0; refund_events=set()
    push_recorded_known=push_recorded_true=0
    for r in rows:
        if _nfl_recorded_push_scope(r,market) and not blank(r.get("push_recorded")):
            # The CSV spelling "False" is a known negative, not a truthy flag.
            value=r["push_recorded"]
            if type(value) is bool:
                is_push=value
            elif value in ("True","False"):
                is_push=value=="True"
            else:
                raise ValueError("invalid recorded-push indicator")
            push_recorded_known+=1
            push_recorded_true+=is_push
        diff=r.get("final_margin")
        if blank(diff) and not blank(r.get("home_score")) and not blank(r.get("away_score")):
            diff=float(r["home_score"])-float(r["away_score"])
        if not blank(diff):
            diff=float(diff)
            if not math.isfinite(diff): raise ValueError("invalid observed margin")
            final_diffs.append(diff)
        # Both inputs use home-margin (spread) or total points (total);
        # these are observed score differences, never model picks or grades.
        if market in {"spread","total"}:
            d=r.get("recorded_line_score_difference")
            if blank(d) and not blank(r.get("actual")) and not blank(r.get("market_implied_point")):
                d=float(r["actual"])-float(r["market_implied_point"])
            if not blank(d):
                d=float(d)
                if not math.isfinite(d): raise ValueError("invalid recorded line comparison")
                line_diffs.append(d)
        raw_grade_n+=r.get("source_grade") in ("W","P","L")
        raw_reported_pushes+=r.get("source_grade")=="P"
        reasons=r.get("reasons") or []
        if isinstance(reasons,str): reasons=json.loads(reasons)
        if "PUSH_OR_TIED_FINAL_EXCLUDED_FROM_BINARY_LOSSES" in reasons and r.get("event_id"):
            refund_events.add((r["event_id"],r.get("model_id") or r.get("model")))
    return dict(push_recorded_known_n=push_recorded_known,
                push_recorded_count=push_recorded_true if push_recorded_known else None,
                push_recorded_basis=({"spread":"Recorded home handicap vs final home margin",
                                      "total":"Recorded total vs final total"}.get(market) if push_recorded_known else None),
                push_verified_known_n=0,push_verified_count=None,
                observed_final_margin_n=len(final_diffs),
                observed_tied_final_n=sum(d==0 for d in final_diffs) if final_diffs else None,
                observed_decisive_final_n=sum(d!=0 for d in final_diffs) if final_diffs else None,
                arithmetic_line_comparison_n=len(line_diffs),
                arithmetic_line_equal_n=sum(d==0 for d in line_diffs) if line_diffs else None,
                arithmetic_line_non_equal_n=sum(d!=0 for d in line_diffs) if line_diffs else None,
                arithmetic_above_line_n=sum(d>0 for d in line_diffs) if line_diffs else None,
                arithmetic_below_line_n=sum(d<0 for d in line_diffs) if line_diffs else None,
                raw_wpl_grade_source_rows=raw_grade_n,raw_reported_push_source_rows=raw_reported_pushes if raw_grade_n else None,
                verified_research_refund_event_models_n=len(refund_events))


def _population_labels(s,m,cohort):
    market_name={"moneyline":"outright winner", "total":"full-game points/runs/goals total",
                 "spread":{"MLB":"run line","NHL":"puck line","MLS":"handicap"}.get(s,"spread / ATS")}.get(m,m)
    if m=="moneyline" and s=="MLS":
        market_name="outright result; regulation 1X2 when source terms support it"
    return dict(market_label=market_name,population_unit="Source rows within this sport, market, model and named evidence cohort; not the scheduled census.",
                binary_denominator_basis="Decisive outcomes on the same side/contract with model and benchmark for paired losses; market-only when no paired population exists.",
                point_denominator_basis="Rows with BOTH model and market point errors on the identical final; exact line matches remain in MAE.",
                arithmetic_denominator_basis=("No signed line for outright winners; ties reported as final-score observations."
                    if m=="moneyline" else "Known recorded line and final on home-margin or total scale; above/equal/below are source arithmetic, not ATS or O/U grades."),
                tie_push_basis=("A regulation draw is a third settled category, never a binary loss or a push."
                    if s=="MLS" and m=="moneyline" else
                    "A tied final or exact numeric line match does not establish an operator refund. Binary scores exclude nondecisive outcomes."),
                operator_wpl_basis="No authenticated operator settlement receipt is consumed here. W/P/L and push rates remain unknown; source-reported and research outcomes are separate.",
                population_status="NO_VERIFIED_ROWS_IN_THIS_COHORT" if cohort=="UNVERIFIED_SCOPE" else "SOURCE_COHORT_ONLY")


def nfl_denominator_audit(rows):
    """Describe this repository's native NFL OOF population only."""
    from pipelines.cards.nfl_historical_benchmark import COHORT, MODEL, SCHEDULE_SHA
    subset=[r for r in rows if r.get("sport")=="NFL" and r.get("evidence_cohort")==COHORT
            and r.get("model_id")==MODEL and r.get("source_sha256")==SCHEDULE_SHA]
    by_market={}; event_sets=[]
    for market in MARKETS:
        group=[r for r in subset if r["market"]==market]
        ids={r["game_id"] for r in group}
        if len(ids)!=len(group): raise ValueError("duplicate NFL game in denominator audit")
        event_sets.append(ids)
        detail=_source_counts(group,market)
        by_market[market]=dict(source_event_n=len(ids),**detail,
            binary_model_market_scored_n=sum(r.get("reference_outcome") in (0,1)
                and r.get("reference_p_model") is not None and r.get("reference_p_market") is not None for r in group),
            paired_point_mae_n=sum(not blank(r.get("model_absolute_error")) and
                                   not blank(r.get("market_absolute_error")) for r in group),
            operator_wpl_verified_n=0,operator_push_count=None,operator_push_rate=None)
    if any(ids!=event_sets[0] for ids in event_sets): raise ValueError("unmatched NFL market populations")
    return dict(sport="NFL",cohort=COHORT,model=MODEL,source_sha256=SCHEDULE_SHA,
                unique_games=len(event_sets[0]),seasons=sorted({int(r["season"]) for r in subset}),
                game_scope="Regular-season native QB OOF replay with untimed recorded prices",
                market_counts=by_market,external_replay_membership="NOT_RECONCILED",
                note="Counts are derived from this archive; a matching number does not identify another provider's event set or exclusion policy.")


def score_groups(rows):
    groups=defaultdict(list)
    for r in rows:
        groups[r["sport"],r.get("market"),r.get("model_id") or "",r["evidence_cohort"]].append(r)
    for s in SPORTS:
        for m in MARKETS:
            if not any(k[0]==s and k[1]==m for k in groups):
                groups[s,m,"","UNVERIFIED_SCOPE"]=[]
    score=[]
    for (s,m,model,cohort),rr in sorted(groups.items()):
        paired=[]; marketonly=[]
        for x in rr:
            q=probability(x.get("reference_p_market")); p=probability(x.get("reference_p_model"))
            y=x.get("reference_outcome")
            if y in (0,1,"0","1") and q is not None:
                y=int(y); marketonly.append((q,y))
                if p is not None: paired.append((p,q,y))
        matched=[(q,y) for _,q,y in paired] if paired else marketonly
        def metrics(pys):
            if not pys:return None,None,0
            loss=[_binary(p,y) for p,y in pys]; log=[x[1] for x in loss]
            return float(np.mean([x[0] for x in loss])),(float(np.mean(log)) if all(map(math.isfinite,log)) else None),sum(math.isinf(v) for v in log)
        bm,lm,im=metrics([(p,y) for p,_,y in paired]); bq,lq,iq=metrics(matched)
        prior=[(probability(x.get("naive_prior_p_home")), int(x["reference_outcome"])) for x in rr
               if not blank(x.get("naive_prior_p_home")) and x.get("reference_outcome") in (0,1,"0","1") and m=="moneyline"]
        prior_b,prior_log,_=metrics(prior)
        three=[r for r in rr if r.get("target")=="THREE_WAY_REGULATION" and r.get("source_eligible") is True]
        def three_loss(x):
            probs=[x["p_novig_close"],x["p_draw"],x["p_away"]]
            winner=["HOME","DRAW","AWAY"].index(x["outcome"])
            return sum((p-int(i==winner))**2 for i,p in enumerate(probs))
        # No credit for predicting a 1X2 draw by scoring it as a binary home loss.
        # Display rows with model probabilities only on the attributed matched population.
        points=[(x["model_absolute_error"],x["market_absolute_error"]) for x in rr
                if not blank(x.get("model_absolute_error")) and not blank(x.get("market_absolute_error"))]
        display_rows = [r for r in rr if r.get("snapshot_comparison_status") == DISPLAY_COHORT]
        sport_losses = [float(r["sporting_winner_brier"]) for r in display_rows]
        score.append(dict(sport=s,market=m,model=model or None,cohort=cohort,source_rows=len(rr),
            sporting_winner_observed_n=len(sport_losses),
            sporting_winner_model_brier=float(np.mean(sport_losses)) if sport_losses else None,
            displayed_unmatched_price_pair_n=len(display_rows),
            **_population_labels(s,m,cohort), **_source_counts(rr,m),
            paired_point_error_n=len(points),model_mae=float(np.mean([a for a,_ in points])) if points else None,
            market_mae=float(np.mean([b for _,b in points])) if points else None,
            identified_events=len({x["event_id"] for x in rr if x.get("event_id")}),
            admitted_clv_n=sum(admitted(r) for r in rr),decisive_paired_n=len(paired),
            decisive_market_reference_n=len(matched),same_cohort_model_brier=bm,same_cohort_market_brier=bq,
            brier_delta=None if bm is None else bm-bq,model_log_loss=lm,market_log_loss=lq,
            infinite_log_loss_cases_model=im,infinite_log_loss_cases_market=iq,model_calibration_slope=_slope([(p,y) for p,_,y in paired]),
            coin_brier=.25 if matched else None,coin_log_loss=math.log(2) if matched else None,
            historical_home_prior_n=len(prior), historical_home_prior_brier=prior_b, historical_home_prior_log_loss=prior_log,
            three_way_decisions=len(three),three_way_draws=sum(x["outcome"]=="DRAW" for x in three),
            three_way_market_brier_sum=float(np.mean([three_loss(x) for x in three])) if three else None,
            three_way_uniform_brier_sum=(2/3) if three else None,
            always_home_accuracy=float(np.mean([y for _,y in matched])) if matched and m=="moneyline" else None,
            known_push_status_rows=0,pushes=None,push_rate=None,operator_wpl_verified_n=0,
            # Existing adapters expose source arithmetic or diagnostic grades,
            # not a distinct authenticated operator settlement receipt.
            operator_wins=None,operator_losses=None,
            qualification="DIAGNOSTIC_ONLY" if rr else "UNVERIFIED",
            policy_status="HOLD"))
    return score


def historical_inputs():
    from pipelines.cards.nfl_historical_benchmark import historical_rows
    from pipelines.cards.nba_close_point_reference import nba_close_point_rows
    from pipelines.cards.close_benchmark_source import load_benchmark_rows,load_nba_oos_rows,load_cfb_oos_rows
    src=load_benchmark_rows()
    public=public_rows(src)
    by_ref={r["source_event_ref"]:r for r in src}
    for r in public:
        if not r["source_eligible"]:r["reference_outcome"]=None
        r["final_margin"]=r["home_score"]-r["away_score"];r["final_total"]=r["home_score"]+r["away_score"]
    archive=[]
    for r in [*load_nba_oos_rows(src),*load_cfb_oos_rows(src)]:
        good=r["status"]=="ADMITTED_RETROSPECTIVE_ONLY"; q=r["p_market"] if good else None
        ref=by_ref.get(r.get("source_event_ref"))
        x=dict(r, market="moneyline", side="HOME",evidence_cohort=r["sport"]+"_REUSED_OOS_VS_PUBLISHED_CONSENSUS",
               historical_p_home=r["p_model"],p_model=None,p_market=None,
               reference_p_model=r["p_model"] if good else None,reference_p_market=q,
               reference_outcome=r["outcome"] if good else None, p_novig_close=q,
               close_source="CONSENSUS_RESEARCH" if good else "MISSING",
               # Home-side discrepancy with consensus is NOT original selection CLV.
               home_model_minus_consensus_close_pp=100*(r["p_model"]-q) if good else None,
               final_margin=ref["home_score"]-ref["away_score"] if ref else None,
               final_total=ref["home_score"]+ref["away_score"] if ref else None)
        archive.append(_norm(x))
    for r in historical_rows():
        x=_norm(r)
        if x.get("oof_point") is not None:
            obs=x["final_margin"] if x["market"]=="spread" else x["final_total"]
            market=-x["recorded_line"] if x["market"]=="spread" else x["recorded_line"]
            x.update(model_absolute_error=abs(x["oof_point"]-obs),market_absolute_error=abs(market-obs))
        archive.append(x)
    for r in nba_close_point_rows():
        archive.append(_norm(dict(r,evidence_cohort="RECONSTRUCTED_NBA_POINT_VS_PUBLISHED_BOOK_CLOSE")))
    return public+archive


def weekly_baseline(paths,output,*,book=None,from_table=None,clv_evidence=()):
    """Regenerate a single table; raw inputs can add admissions, derived historical rows cannot."""
    import tempfile
    from scripts.cross_sport_evaluation import evaluate
    from pipelines.cards.cross_sport_clv_dataset import enrich_clv_table
    from pipelines.cards.cross_sport_clv_pool import fit_clv_pool
    from pipelines.cards.cross_sport_feature_audit import feature_columns,pooled_filter_audit
    # Carry the parent digest forward; use the successor admission rules for every weekly score.
    with tempfile.TemporaryDirectory() as td:
        base=Path(td)/"source"
        old=evaluate(paths,base,book=book,from_table=from_table,
                     cohort="same-cutoff" if paths or not from_table else "historical-snapshot")
        with (base/"evaluation.csv").open(newline="",encoding="utf8") as f:
            raw=list(csv.DictReader(f))
    native=normalized_native(enrich_clv_table(raw,[*paths,*clv_evidence],book=book))
    if book:
        raise ValueError("WEEKLY_STANDARD_REQUIRES_FROZEN_SOURCE_POLICIES_NO_AD_HOC_BOOK")
    rows=native+historical_inputs()
    for r in rows:
        # Source grades are separate from settled operator contracts. Unknown is not 'no push'.
        r.update(feature_columns(r))
    fit=fit_clv_pool(rows)
    cells=score_groups(rows)
    lookup={(x["sport"],x.get("market"),x.get("model_id") or "",x["evidence_cohort"]):[] for x in rows}
    for x in rows:lookup[x["sport"],x.get("market"),x.get("model_id") or "",x["evidence_cohort"]].append(x)
    for s in cells:
        group=lookup.get((s["sport"],s["market"],s["model"] or "",s["cohort"]),[])
        clv=[x["clv_pp"] for x in group if admitted(x)]
        s.update(raw_clv_pp=float(np.mean(clv)) if clv else None)
    fm={r["market"]:r.get("population_market_mean_pp") for r in fit["market_rows"]}
    fs={r["sport"]:r.get("adjusted_movement_pp") for r in fit["sport_rows"]}
    fa={(r["sport"],r["model"]):r for r in fit["model_rows"]}
    for cell in cells:
        cell["shrunk_clv_pp"]=None;cell["clv_z_descriptive"]=None;cell["clv_t"]=None
        cell["clv_t_basis"]="No per-cell SE or outcome-driven t threshold; fitted overall conditional SE reported separately."
        if cell["admitted_clv_n"] and fit["pooled_clv_pp"] is not None:
            arm=fa.get((cell["sport"],cell["model"]),{})
            a=0. if arm.get("status")=="ALIASED_WITH_SPORT" else arm.get("deviation_within_sport_pp")
            z,b=fm.get(cell["market"]),fs.get(cell["sport"])
            if all(x is not None for x in (a,z,b)):cell["shrunk_clv_pp"]=a+z+b
        # Purely descriptive standardized deviations within sport AND market; never a promotion test.
        if cell["raw_clv_pp"] is not None:
            xs=[r["clv_pp"] for r in rows if r["sport"]==cell["sport"] and r["market"]==cell["market"] and admitted(r)]
            sd=np.std(xs,ddof=1) if len(xs)>1 else 0.
            if sd>0:cell["clv_z_descriptive"]=(cell["raw_clv_pp"]-float(np.mean(xs)))/float(sd)
    from pipelines.cards.close_benchmark_source import NBA_MODELS, CFB_MODELS
    controls={"NBA":NBA_MODELS[0],"CFB":CFB_MODELS[0]}
    cmp=[r for r in rows if r.get("evidence_cohort")==r["sport"]+"_REUSED_OOS_VS_PUBLISHED_CONSENSUS"
         and r.get("model")==controls.get(r["sport"]) and r.get("reference_outcome") in (0,1)
         and r.get("reference_p_market") is not None]
    from pipelines.cards.paired_brier_uncertainty import paired_brier_uncertainty
    uncertainty = paired_brier_uncertainty(cmp, controls)
    if len({(r["sport"],r["event_id"]) for r in cmp})!=len(cmp):raise ValueError("DUPLICATE_BENCHMARK_CONTROL")
    bm=float(np.mean([(r["reference_p_model"]-r["reference_outcome"])**2 for r in cmp])) if cmp else None
    bq=float(np.mean([(r["reference_p_market"]-r["reference_outcome"])**2 for r in cmp])) if cmp else None
    diagnostics=dict(endpoint="Paired retrospective Brier, one baseline control per fixture, against Bet Better consensus. Not CLV or prospective evidence.",
                     controls=controls,paired_uncertainty=uncertainty,n=len(cmp),slates=len({r["slate"] for r in cmp}),groups=dict(Counter(r["sport"] for r in cmp)),
                     model_brier=bm,market_brier=bq,coin_brier=.25 if cmp else None,delta_brier=bm-bq if cmp else None,
                     gap_orientation="HOME",mean_home_model_minus_consensus_pp=float(np.mean([r["home_model_minus_consensus_close_pp"] for r in cmp])) if cmp else None)
    report=dict(schema="sports.cross_sport_scorecard.v2",purpose="Research; no authority transition",
        primary=fit,retrospective_probability_check=diagnostics,entry_baseline="Zero by definition for a market price compared with itself. This is not an observed mean price movement.",
        naive="Binary decisive coin p=0.5. Always-home is pick accuracy only. No invented training-only team or league average.",
        estimands="Signed model disagreements, same-contract market movement and executable-entry price value have different meanings. Only the enrolled selected-side same-book no-vig close minus cutoff, multiplied by 100, enters the population fit.",
        nfl_denominator_audit=nfl_denominator_audit(rows),
        price_classes=dict(Counter(r["close_source"] for r in rows)),
        archive_sources=dict(Counter(r["evidence_cohort"] for r in rows)),
        original_archive_inputs=old.get("inputs"),original_normalized_table_sha256=old.get("reviewed_parent_table_sha256",old["table"]["sha256"]),
        successor_normalized_table_sha256=old["table"]["sha256"],
        source_counts_are_not_event_counts=True,
        coverage=[dict(sport=s,contract_rows=sum(r["sport"]==s for r in rows),
                       admitted_true_clv_pairs=sum(r["sport"]==s and admitted(r) for r in rows),
                       schedule_coverage="NOT_ESTABLISHED_BY_ARCHIVES") for s in SPORTS],
        pooled_filter=pooled_filter_audit(rows),
        screening="Exploratory. No automatic candidate or promotion at 200 games, t=2, positive CLV or an attractive point estimate.",
        source_methods="Bet Better/Edward Glush, CC BY 4.0, DOI 10.17632/5mygfmbjsj.1, corresponding publisher downloads; Odds-API.io/Outlier AS, CC BY 4.0; nflverse/nfldata, CC BY 4.0. See the repository source notes for per-file hashes, transformations, scopes and terms.",
        official_units=0.0,action_authority=False)
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    emit_csv(out/"evaluation.csv",rows,("sport","league","season","game_id","market","model_id","evidence_cohort","side","p_frozen_selected","p_novig_cutoff","p_novig_close","close_source","clv_pp","clv_status"))
    emit_csv(out/"scorecard.csv",cells)
    report["artifacts"]={n:{"sha256":sha256((out/n).read_bytes()).hexdigest(),"rows":c}
                         for n,c in (("evaluation.csv",len(rows)),("scorecard.csv",len(cells)))}
    from pipelines.cards.cross_sport_citation import source_notes
    notes = source_notes(report).encode("utf-8")
    (out/"source-notes.md").write_bytes(notes)
    report["source_notes"] = {"file": "source-notes.md", "sha256": sha256(notes).hexdigest()}
    (out/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True,allow_nan=False)+"\n")
    return report
