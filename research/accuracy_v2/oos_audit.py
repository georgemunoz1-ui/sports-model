"""Paired date bootstrap of deployed weights and OOS Brier differences.

Descriptive intervals conditional on overlapping training histories. With
10-20 dates uncertainty can be large. No nested refits or promotion here.
"""
from collections import defaultdict
from datetime import date
from random import Random
from statistics import mean
from .select_pick import bh, fit, logit, blend_logit, is_approved


def run_oos_lambda_audit(ledger, *, first_test_date, n_boot=1999, seed=20261220):
    if n_boot < 99:
        raise ValueError("Insufficient resamples")
    start = date.fromisoformat(first_test_date)
    groups = defaultdict(list)
    seen, dates = set(), {}
    for r in ledger:
        key = r['league'],r['market_type']
        game = r['event_id']
        identity = key,game,r['snapshot_hash']
        if not all(isinstance(v,str) and v.strip() for v in (*key,game,r['snapshot_hash'],r['side'])):
            raise ValueError("Missing identity")
        day, resolved = map(date.fromisoformat, (r['date'],r['resolved_on']))
        if (identity in seen or resolved<day or
                dates.setdefault((key[0],game),day)!=day or r['outcome'] not in (0,1)):
            raise ValueError("Invalid binary ledger, duplicate or cross-fold event")
        seen.add(identity)
        a = logit(r['fair_prob'])
        groups[key].append((day,resolved,r,(a,logit(r['model_prob'])-a,r['outcome'])))

    stats, predictions = [], []
    for key,rows in sorted(groups.items()):
        folds = []
        for day in sorted({d for d,*_ in rows if d>=start}):
            train = [point for d,end,_,point in rows if d<day and end<day]
            weight = fit(train)
            if weight is None:
                continue
            w = min(1.,max(0.,weight))
            losses = []
            for d,_,r,(_,_,y) in rows:
                if d!=day:
                    continue
                fair = r['fair_prob']
                p = blend_logit(r['model_prob'],fair,w) if w else fair
                delta = (p-y)**2-(fair-y)**2
                losses.append(delta)
                predictions.append(dict(r,lam_deploy=w,prediction=p,brier_delta=delta,
                                        train_rows=len(train)))
            folds.append((day.isoformat(),w,sum(losses),len(losses)))
        def summarize(sample):
            return mean(x[1] for x in sample), sum(x[2] for x in sample)/sum(x[3] for x in sample)
        lam,delta = summarize(folds) if folds else (None,None)
        lo,hi,pval = None,None,1.
        if len(folds)>1:
            rng = Random(seed)
            pairs = [summarize(rng.choices(folds,k=len(folds))) for _ in range(n_boot)]
            lo = sorted(x for x,_ in pairs)[int(.025*(n_boot-1))]
            hi = sorted(y for _,y in pairs)[-1-int(.025*(n_boot-1))]
            # One-sided centered test for improvement over the market.
            pval = (1+sum(y-delta<=delta for _,y in pairs))/(n_boot+1)
        held_days = {x[0] for x in folds}
        stats.append(dict(league=key[0],market_type=key[1],n_picks=sum(x[3] for x in folds),
                          n_games=len({r['event_id'] for d,_,r,_ in rows if d.isoformat() in held_days}),
                          lam_hat=lam,lam_fold_ci_lo=lo,brier_d_ci_hi=hi,oos_brier_delta=delta,
                          p_value=pval,lam_by_date={x[0]:x[1] for x in folds}))
    passes = bh({i:s['p_value'] for i,s in enumerate(stats)})
    for i,s in enumerate(stats):
        s['bh_pass'] = passes[i]
        s['approved'] = is_approved(**{k:s[k] for k in (
            'n_picks','n_games','lam_hat','lam_fold_ci_lo','brier_d_ci_hi','oos_brier_delta','bh_pass')})
    return stats,predictions
