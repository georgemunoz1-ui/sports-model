"""Exploratory event-weighted model of authenticated selected-side price movement.

Market is a fixed effect; sport and model within sport are zero-mean random
effects. The model never reads final outcomes, model probabilities or proxies.
"""
from collections import Counter
from datetime import date
import math
from numbers import Real

import numpy as np


BASIS = "AUTHENTICATED_SAME_BOOK_EXACT_CONTRACT_NO_VIG"


def _profile(d, base, kernel, cap):
    """1D profile of the contrast restricted likelihood, including zero."""
    L = np.linalg.cholesky(base)
    B = np.linalg.solve(L, kernel)
    B = np.linalg.solve(L, B.T).T
    lam, eig = np.linalg.eigh((B+B.T)/2)
    lam = np.maximum(lam, 0)
    z2 = (eig.T @ np.linalg.solve(L, d))**2
    def loss(v):
        return float(np.sum(np.log1p(v*lam)+z2/(1+v*lam)))
    grid = np.r_[0., np.geomspace(cap*1e-12, cap, 60)]
    vals = [loss(x) for x in grid]
    best = int(np.argmin(vals))
    lo, hi = grid[max(0,best-1)], grid[min(len(grid)-1,best+1)]
    for _ in range(40):
        x, y = (2*lo+hi)/3, (lo+2*hi)/3
        if loss(x)<loss(y):
            hi = y
        else:
            lo = x
    return min([grid[best], (lo+hi)/2],key=loss)


def _reml(d, V, kernels):
    scale = max(float(np.mean(d*d)), float(np.mean(np.diag(V))), 1e-8)
    cap = scale * 1e4
    fits = []
    for initial in (np.zeros(len(kernels)), np.full(len(kernels),scale)):
        vals = initial.copy()
        for _ in range(100):
            old=vals.copy()
            for j,K in enumerate(kernels):
                base = V + sum(v*k for i,(v,k) in enumerate(zip(vals,kernels)) if i!=j)
                vals[j]=_profile(d,base,K,cap)
            if np.max(np.abs(vals-old)) < 1e-7*(scale+np.max(vals)):
                cov = V + sum(v*k for v,k in zip(vals,kernels))
                score = np.linalg.slogdet(cov)[1] + d @ np.linalg.solve(cov,d)
                if np.max(vals)<cap*.999:
                    fits.append((score,vals.copy()))
                break
    return min(fits, key=lambda a:a[0])[1] if fits else None


def _model(cells, sums, counts, out):
    """Model y = X beta + Z_s b_s + Z_arm b_arm + e at the cell-mean level.

    e has full Pacific-slate clustered covariance; no diagonal independence
    assumption for models sharing events. Evaluate the REML contrast likelihood
    before fitting the GLS population market means. No arbitrary ridge, imputed
    precision or substitute for nonidentifiable cell means.
    """
    weights = counts.sum(axis=0)
    y = sums.sum(axis=0)/weights
    B = len(counts)
    sports = sorted({s for s,m,k in cells})
    arms = sorted({(s,m) for s,m,k in cells})
    markets = sorted({k for s,m,k in cells})
    out["target_market_weights"] = {k:1/len(markets) for k in markets}
    for k in markets:
        ix = [i for i,(_,_,mk) in enumerate(cells) if mk==k]
        out["market_rows"].append(dict(market=k,event_weight=float(weights[ix].sum()),
                                        raw_mean_pp=float(np.average(y[ix],weights=weights[ix])),
                                        population_market_mean_pp=None))
    for sport in sports:
        out["sport_rows"].append(dict(sport=sport,adjusted_movement_pp=None,
                                       effect_scope=("SPORT_AND_SINGLE_MODEL_COMBINED"
                                                     if sum(ss==sport for ss,m in arms)==1 else "SPORT")))
    for s,m in arms:
        singleton=sum(ss==s for ss,mm in arms)==1
        out["model_rows"].append(dict(sport=s,model=m,status="ALIASED_WITH_SPORT" if singleton else
                                      "INSUFFICIENT_COMPARABLE_BLOCKS",deviation_within_sport_pp=None))
    if len(sports)<2:
        return "ONE_SPORT_ONLY"
    if len(sports)<3 or B<8 or np.min((counts>0).sum(axis=0))<2:
        return "INSUFFICIENT_RANDOM_EFFECT_REPLICATION"
    # Market/location differences must not be mistaken for between-sport movement.
    graph={sports[0]}
    while True:
        shared={k for s,m,k in cells if s in graph}
        expanded={s for s,m,k in cells if k in shared}
        if expanded==graph:
            break
        graph=expanded
    if len(graph)!=len(sports) or any(len({s for s,m,kk in cells if kk==k})<2 for k in markets):
        return "MARKET_SPORT_OVERLAP_REQUIRED"
    def design(values,levels):
        return np.array([[float(v==l) for l in levels] for v in values])
    X=design([k for s,m,k in cells],markets)
    Z=design([s for s,m,k in cells],sports)
    A=design([(s,m) for s,m,k in cells],arms)
    U=np.linalg.qr(X,mode="complete")[0][:,len(markets):]
    h=(sums-counts*y)/weights
    V=h.T @ h * B/(B-1)
    # Requiring full-rank measured sampling covariance is intentionally
    # conservative: neither zero measured variation nor copies of identical
    # outcomes are substitutes for independent contrasts.
    eig=np.linalg.eigvalsh(V)
    if eig[-1]<=1e-14 or eig[0]<=eig[-1]*1e-10:
        return "CLUSTER_COVARIANCE_NOT_IDENTIFIABLE"
    full=[Z@Z.T]
    ks=U.T@full[0]@U
    ka=U.T@(A@A.T)@U
    if len(arms)>len(sports):
        if np.linalg.matrix_rank(np.column_stack([ks.ravel(),ka.ravel()]),tol=1e-9)<2:
            return "MODEL_SPORT_VARIANCES_ALIASED"
        full.append(A@A.T)
    vals=_reml(U.T@y,U.T@V@U,[U.T@K@U for K in full])
    if vals is None:
        return "RESTRICTED_LIKELIHOOD_NOT_CONVERGED"
    C=V+sum(v*K for v,K in zip(vals,full))
    precision_X=np.linalg.solve(C,X)
    cov_beta=np.linalg.inv(X.T@precision_X)
    beta=cov_beta@precision_X.T@y
    alpha=np.linalg.solve(C,y-X@beta)
    target=np.full(len(beta),1/len(beta))
    mu=float(target@beta)
    se=math.sqrt(float(target@cov_beta@target))
    out.update(pooled_clv_pp=mu,pooled_se_pp=se,
               pooled_interval95_pp=[mu-1.95996398454*se,mu+1.95996398454*se],
               interval_status="CONDITIONAL_REML_GLS_NORMAL_APPROXIMATION",
               variance_components_pp2={"sport_or_combined_with_singleton_models":float(vals[0]),
                                         "model_within_sport":float(vals[1]) if len(vals)>1 else None})
    for rec,v in zip(out["market_rows"],beta):
        rec["population_market_mean_pp"]=float(v)
    arm_effects = vals[1]*(A.T@alpha) if len(vals)>1 else np.zeros(len(arms))
    for rec,v in zip(out["sport_rows"],vals[0]*(Z.T@alpha)):
        if rec["effect_scope"]=="SPORT_AND_SINGLE_MODEL_COMBINED":
            v += arm_effects[next(i for i,(s,m) in enumerate(arms) if s==rec["sport"])]
        rec["adjusted_movement_pp"]=float(v)
    if len(vals)>1:
        for rec,v in zip(out["model_rows"],arm_effects):
            if rec["status"]!="ALIASED_WITH_SPORT":
                rec.update(status="ESTIMATED",deviation_within_sport_pp=float(v))
    return "DESCRIPTIVE_REML_POPULATION_ESTIMATE"


def fit_clv_pool(rows):
    """Random-effects population CLV in percentage points; raw event mean separate."""
    records, seen, dates, contracts = [], set(), {}, {}
    n = rejected = 0
    for r in rows:
        n += 1
        if r.get("clv_status") != "ADMITTED" or r.get("clv_basis") != BASIS:
            rejected += 1
            continue
        s, e, d, m, k, c = (r[key] for key in ("sport","event_id","slate","model","market","contract_id"))
        if not all(isinstance(x,str) and x.strip() and x.strip()==x for x in (s,e,d,m,k,c)):
            raise ValueError("required event, slate, arm and exact contract identities")
        if k not in ("moneyline","spread","total") or date.fromisoformat(d).isoformat()!=d:
            raise ValueError("unknown market or malformed Pacific slate")
        p,q = r["p_open"],r["p_close"]
        if not all(isinstance(x,Real) and not isinstance(x,bool) and math.isfinite(x) and 0<x<1 for x in (p,q)):
            raise ValueError("invalid paired no-vig probabilities")
        if (s,e,m,k,c) in seen or dates.setdefault((s,e),d) != d:
            raise ValueError("duplicate observation or inconsistent event slate")
        if contracts.setdefault((s,e,k,c),(p,q)) != (p,q):
            raise ValueError("inconsistent quote pair for selected-side contract")
        seen.add((s,e,m,k,c))
        records.append((d,s,e,m,k,c,100*(q-p)))
    out = dict(schema="sports.cross_sport_clv_pool.v1", qualification="EXPLORATORY_ONLY",
               metric="100 * (selected-side closing no-vig probability - selected-side entry no-vig probability)",
               estimand="Population mean selected-side price movement for exchangeable sports and model arms (zero-mean random intercepts), equal weights across represented comparable markets. Within cells, each event's unit of weight is divided across all its admitted contract/arm selections. Conditional on authenticated, observed price pairs.",
               method="Cell-mean mixed-effects GLS with restricted-likelihood variance components, market fixed means, sport and model-within-sport Gaussian random intercepts. No ROI, model-accuracy or promotion claim.",
               uncertainty="GLS standard error conditional on estimated variance components and full event-weighted Pacific-slate cluster covariance. Normal interval is approximate, especially with few sports; assumes independent slate blocks and effect exchangeability. Model selection and missing prices are not accounted for.",
               input_rows=n, excluded_rows=rejected, admitted_rows=len(records), n_events=len(dates),
               n_slates=len(set(dates.values())), n_sports=len({s for s,e in dates}),
               raw_event_mean_pp=None, pooled_clv_pp=None, pooled_se_pp=None, pooled_interval95_pp=None,
               interval_status="INSUFFICIENT_BLOCK_SUPPORT", market_rows=[], sport_rows=[], model_rows=[],
               variance_components_pp2={}, target_market_weights={})
    if not records:
        return dict(out,status="NO_ADMITTED_CLV_PAIRS")
    mult = Counter((s,e) for d,s,e,m,k,c,delta in records)
    days = sorted(set(dates.values()))
    cells = sorted({(s,m,k) for d,s,e,m,k,c,delta in records})
    dj,cj = {x:i for i,x in enumerate(days)}, {x:i for i,x in enumerate(cells)}
    count = np.zeros((len(days),len(cells)))
    sums = np.zeros_like(count)
    for d,s,e,m,k,c,delta in sorted(records):
        i,j = dj[d],cj[s,m,k]
        w = 1/mult[s,e]
        count[i,j] += w
        sums[i,j] += w*delta
    mean = float(sums.sum()/count.sum())
    out["raw_event_mean_pp"] = mean
    out["status"] = _model(cells, sums, count, out)
    return out
