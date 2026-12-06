"""Paired retrospective control-versus-consensus Brier uncertainty; never CLV."""
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
import json


def _prob(x):
    if isinstance(x,bool) or x is None:
        raise ValueError("INVALID_PAIRED_PROBABILITY")
    try:
        p=Decimal(str(x))
    except InvalidOperation as exc:
        raise ValueError("INVALID_PAIRED_PROBABILITY") from exc
    if not p.is_finite() or not 0<=p<=1:
        raise ValueError("INVALID_PAIRED_PROBABILITY")
    return p


def _as_float(d):
    # Report deterministic decimal precision with no BLAS/platform dependency.
    return float(d.quantize(Decimal("1e-15"))) or 0.0


def _contrast(panel):
    n=len(panel)
    blocks=defaultdict(list)
    for day,delta in panel:
        blocks[day].append(delta)
    g=len(blocks)
    out=dict(events=n,pacific_slates=g,delta_brier=None,direction="NO_PAIRED_EVENTS",
             slate_cluster_se=None,interval95=None,interval_status="NO_PAIRED_EVENTS")
    if not n:
        return out
    n_dec=Decimal(n)
    mean=sum((v for d,v in panel),Decimal(0))/n_dec
    out.update(delta_brier=_as_float(mean),direction=(
        "NATIVE_LOWER_BRIER" if mean<0 else "CONSENSUS_LOWER_BRIER" if mean>0 else "EQUAL_BRIER"),
        first_slate=min(blocks),last_slate=max(blocks),
        min_events_per_slate=min(map(len,blocks.values())),max_events_per_slate=max(map(len,blocks.values())))
    if g<8:
        out["interval_status"]="FEWER_THAN_EIGHT_PACIFIC_SLATES"
        return out
    # CR1 intercept-only covariance of the paired event mean, not an IID
    # SE or a mean of unweighted daily means. Paired rows never split.
    squares=sum(((sum(vs)-len(vs)*mean)**2 for vs in blocks.values()),Decimal(0))
    se=(Decimal(g)/Decimal(g-1)*squares).sqrt()/n_dec
    if se==0:
        out["interval_status"]="NO_OBSERVED_BETWEEN_SLATE_VARIATION"
        return out
    width=Decimal("1.959963984540054")*se
    out.update(slate_cluster_se=_as_float(se),interval95=[_as_float(mean-width),_as_float(mean+width)],
               interval_status="DESCRIPTIVE_CLUSTER_NORMAL_95")
    return out


def paired_brier_uncertainty(rows, controls):
    """Use already matched, decisive controls in one preselected source cohort.

    Positive loss delta favors the publisher's consensus probability. Each
    game occurs once; different arms, quote vintages or mismatched final
    populations cannot enter this contrast. This routine does not reauthenticate
    inputs; the historical source adapters and upstream joins do that work.
    """
    with localcontext() as ctx:
        ctx.prec=50
        seen,refs=set(),set()
        panel=[]
        for r in rows:
            s,e,d,m=(r.get(k) for k in ("sport","event_id","slate","model"))
            ref,run=(r.get(k) for k in ("source_event_ref","native_run"))
            if (not all(isinstance(x,str) and x.strip()==x and x for x in (s,e,d,m,ref,run))
                or controls.get(s)!=m or r.get("status")!="ADMITTED_RETROSPECTIVE_ONLY"
                or r.get("evidence_cohort")!=s+"_REUSED_OOS_VS_PUBLISHED_CONSENSUS"
                or r.get("close_source")!="CONSENSUS_RESEARCH" or r.get("side")!="HOME"
                or r.get("market")!="moneyline" or r.get("settlement")!="FULL_GAME_OT_WINNER"):
                raise ValueError("WRONG_PAIRED_CONTRAST_IDENTITY")
            if date.fromisoformat(d).isoformat()!=d:
                raise ValueError("INVALID_PACIFIC_SLATE")
            if (s,e) in seen or (s,ref) in refs:
                raise ValueError("DUPLICATE_PAIRED_NATIVE_EVENT_OR_CONSENSUS_REFERENCE")
            seen.add((s,e));refs.add((s,ref))
            y=r.get("reference_outcome")
            if type(y) not in (int,str) or str(y) not in ("0","1"):
                raise ValueError("DECISIVE_PAIRED_OUTCOME_REQUIRED")
            p,q=(_prob(r.get(k)) for k in ("reference_p_model","reference_p_market"))
            y=int(y)
            delta=(p-y)**2-(q-y)**2
            panel.append((s,e,m,d,ref,run,y,p,q,delta))
        panel.sort()
        pair_id=sha256()
        for row in panel:
            pair_id.update((json.dumps([str(x) for x in row[:-1]],separators=(",",":"))+"\n").encode())
        per_sport={}
        for sport,model in sorted(controls.items()):
            group=[r for r in panel if r[0]==sport]
            per_sport[sport]=dict(_contrast([(r[3],r[-1]) for r in group]), model_id=model,
                                  native_runs=sorted({r[5] for r in group}))
        return dict(schema="sports.paired_brier_uncertainty.v1",overall=_contrast([(r[3],r[-1]) for r in panel]),
                    per_sport=per_sport,matched_pair_sha256=pair_id.hexdigest(),
                    contrast="Native control home-side binary Brier minus matched publisher consensus home-side binary Brier, one equal-weight decisive game per matched fixture. Positive favors consensus.",
                    uncertainty="Paired event-level mean with Pacific slate CR1 standard error and a descriptive 95% interval (two-sided normal approximation); requires at least eight slates with observed block variation. Subgroup intervals are descriptive and not multiplicity adjusted.",
                    limitations="Reused historical OOS reconstructions versus Bet Better published consensus. Neither provider as-of nor a same-cutoff executable price is authenticated. Serial dependence, repeated teams, model reuse and incomplete matches can limit these intervals. Not a prospective qualification, CLV or betting edge.")
