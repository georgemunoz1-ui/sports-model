"""Incremental diagnostics only. No weight from a test row enters its prediction."""
from collections import Counter
from statistics import mean
from random import Random
from .diagnostics import resolution_star, _fixed
from .murphy_psl import folds, check
from .select_pick import logit, sigmoid


def _logit(p):
    check(p,0)
    return logit(min(1-1e-6,max(1e-6,p)))


def weight(train, offsets, signal, y):
    """Solve bounded logistic score equation conditioning on the current predictors."""
    if not any(signal[i] for i in train):
        return 0.
    lo,hi = -4.,4.
    for _ in range(32):
        mid = (lo+hi)/2
        score = sum((y[i]-sigmoid(offsets[i]+mid*signal[i]))*signal[i] for i in train)
        if abs(score)<1e-12:
            return mid
        if score>0:
            lo = mid
        else:
            hi = mid
    return (hi+lo)/2


def market_increment(rows,min_n=20,bins=8):
    """Hold market logit fixed, add signed logit disagreement fitted on prior dates."""
    y = [r["outcome"] for r in rows]
    m = [r["market_prob"] for r in rows]
    offsets = [_logit(p) for p in m]
    x = [_logit(r["model_prob"])-a for r,a in zip(rows,offsets)]
    for v in y:
        check(0,v)
    actual,ref,aug,weights = [],[],[],[]
    for day,train,test in folds(rows,min_n):
        w = weight(train,offsets,x,y)
        weights.append(dict(date=day,weight=w,n_train=len(train),n_test=len(test)))
        for i in test:
            actual.append(y[i])
            ref.append(m[i])
            aug.append(sigmoid(offsets[i]+w*x[i]))
    if not actual:
        return None
    market = _fixed(ref,actual,bins)
    challenger = _fixed(aug,actual,bins)
    # Paired date blocks conditional on the already frozen rolling predictions.
    interval = None
    if len(weights)>1:
        blocks = []
        start = 0
        for fold in weights:
            end = start+fold["n_test"]
            blocks.append((sum((ref[i]-actual[i])**2-(aug[i]-actual[i])**2
                               for i in range(start,end)),end-start))
            start = end
        rng = Random(20261220)
        draws = []
        for _ in range(1999):
            sums,counts = zip(*rng.choices(blocks,k=len(blocks)))
            draws.append(sum(sums)/sum(counts))
        draws.sort()
        interval = (draws[49],draws[-50])
    return dict(n=len(actual),market=market,market_plus_gap=challenger,
                paired_date_brier_lift_ci95=interval,date_resamples=1999,
                brier_lift=market["brier_raw"]-challenger["brier_raw"],
                delta_res=challenger["resolution_penalized"]-market["resolution_penalized"],
                folds=weights)


def leave_one_signal_in(rows,anchors,outcome_key="outcome",bins=8,min_n=20,order=None):
    """Greedy order chosen anew inside each training set, then frozen for its test date.
    Summaries describe the strategy at each depth. Stopped paths carry forward unchanged.
    Supply only frozen market-blind feature functions.
    """
    rows = list(rows)
    names = sorted(anchors) if order is None else list(order)
    if len(set(names))!=len(names) or not set(names)<=set(anchors):
        raise ValueError("Invalid anchor registry")
    y = [r[outcome_key] for r in rows]
    for v in y:
        check(0,v)
    features = [{k:v for k,v in r.items() if k not in
                 {outcome_key,"outcome","market_prob","fair_prob","model_brier","market_brier","resolved_on"}}
                for r in rows]
    columns = {k:[_logit(anchors[k](r)) for r in features] for k in names}
    counts = [Counter() for _ in names]
    predictions = [[] for _ in range(len(names)+1)]
    actual = []
    for day,train,test in folds(rows,min_n):
        remaining = names[:]
        base = _logit(mean(y[i] for i in train))
        z = [base]*len(rows)
        actual.extend(y[i] for i in test)
        predictions[0].extend(sigmoid(z[i]) for i in test)
        train_y = [y[i] for i in train]
        current = 0.
        for step in range(len(names)):
            winner = None
            for k in remaining:
                col = columns[k]
                w = weight(train,z,col,y)
                proposal = [a+w*b for a,b in zip(z,col)]
                val = resolution_star([sigmoid(proposal[i]) for i in train],train_y,bins)
                if val>current:
                    winner,current,updated = k,val,proposal
            if winner is None:
                remaining.clear()
            else:
                z = updated
                remaining.remove(winner)
                counts[step][winner]+=len(test)
            predictions[step+1].extend(sigmoid(z[i]) for i in test)
    result = []
    if actual:
        baseline = _fixed(predictions[0],actual,bins)
        prev = baseline["resolution_penalized"]
        for i,c in enumerate(counts):
            if not c:
                break
            metrics = _fixed(predictions[i+1],actual,bins)
            res = metrics["resolution_penalized"]
            result.append(dict(step=i+1,added_by_test_rows=dict(c),res_star=res,delta=res-prev,
                               baseline=baseline,metrics=metrics))
            prev = res
    return result
