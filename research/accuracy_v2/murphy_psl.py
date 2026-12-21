"""Descriptive pooled-adjacent-violators decomposition and date-frozen PAV.
RES* is a finite-sample penalty, not an unbiased adaptive partition estimate.
"""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import groupby
from math import fsum, isfinite, log
from random import Random


def check(p, y):
    if (type(p) not in (float, int) or not isfinite(p) or not 0 <= p <= 1
            or type(y) not in (float, int) or y not in (0, 1)):
        raise ValueError("Invalid probability or binary outcome")


def partition(pairs):
    """Aggregate tied scores before PAV. Merge equal fitted levels too."""
    stack = []
    for p, group in groupby(sorted(pairs), key=lambda z: z[0]):
        ys = [y for _, y in group]
        n, hits = len(ys), sum(ys)
        while stack and stack[-1][1]*n >= hits*stack[-1][2]:
            _, h, m = stack.pop()
            hits += h
            n += m
        stack.append((p, hits, n))
    return stack


def breakdown(pairs, labels):
    """Exact raw Brier identity for any fixed partition, including PAV."""
    groups = defaultdict(list)
    for pair, label in zip(pairs, labels, strict=True):
        groups[label].append(pair)
    n = len(pairs)
    pos = sum(y for _, y in pairs)
    base = pos/n
    unc = base*(1-base)
    rel = res = var = cov = penalty = mi = 0.
    for g in groups.values():
        k = len(g)
        avg = fsum(p for p, _ in g)/k
        rate = sum(y for _, y in g)/k
        rel += k*(avg-rate)**2
        res += k*(rate-base)**2
        var += fsum((p-avg)**2 for p, _ in g)
        cov += fsum((p-avg)*(y-rate) for p, y in g)
        if k > 1:
            penalty += k*rate*(1-rate)/(k-1)
        mi += k*fsum(v*log(v/u) for v,u in ((rate,base),(1-rate,1-base)) if v)
    raw = fsum((p-y)**2 for p,y in pairs)/n
    correction = (var-2*cov)/n
    coarsened = rel/n - res/n + unc
    if abs(raw-coarsened-correction)>1e-12:
        raise ArithmeticError("Brier reconciliation")
    return dict(n=n, positives=pos, base_rate=base, uncertainty=unc,
                brier_raw=raw, brier_coarsened=coarsened, reliability=rel/n,
                resolution_raw=res/n, resolution_penalized=(res-penalty)/n,
                within_bin_variance=var/n, within_bin_covariance=cov/n,
                correction=correction, n_blocks=len(groups), mi_resolution_nats=mi/n,
                singletons=sum(len(g)==1 for g in groups.values()))


@dataclass(frozen=True)
class MurphyPSLResult:
    n: int
    n_games: int
    positives: int
    base_rate: float
    uncertainty: float
    brier_raw: float
    brier_coarsened: float
    brier_isotonic: float
    reliability: float
    resolution_raw: float
    resolution_penalized: float
    within_bin_variance: float
    within_bin_covariance: float
    correction: float
    n_blocks: int
    singletons: int
    mi_resolution_nats: float
    discrimination_slope: float | None
    auroc: float | None
    bss_vs_clim: float | None
    res_star_ci95: tuple | None = None


def murphy_decompose_psl(probs, outcomes, game_ids, *, n_boot=500, seed=20261220):
    """Descriptive only. Game-resampled percentile intervals refit all PAV blocks."""
    if type(n_boot) is not int or n_boot < 0 or not len(probs):
        raise ValueError("Invalid resampling or empty sample")
    clusters = defaultdict(list)
    for p,y,gid in zip(probs,outcomes,game_ids,strict=True):
        check(p,y)
        if not isinstance(gid,str) or not gid.strip():
            raise ValueError("Missing game")
        clusters[gid].append((p,y))
    pairs = sorted(zip(probs,outcomes))
    blocks = partition(pairs)
    d = breakdown(pairs,(upper for upper,_,k in blocks for _ in range(k)))
    pos = d["positives"]
    neg = len(pairs)-pos
    slope = auc = skill = None
    if pos and neg:
        cum = credit = 0
        for _,g in groupby(pairs,key=lambda x:x[0]):
            ys = [y for _,y in g]
            wins = sum(ys)
            losses = len(ys)-wins
            credit += wins*(cum+.5*losses)
            cum += losses
        auc = credit/(pos*neg)
        slope = fsum(p/pos if y else -p/neg for p,y in pairs)
        skill = 1-d["brier_raw"]/d["uncertainty"]
    result = MurphyPSLResult(**d,n_games=len(clusters),auroc=auc,
                             brier_isotonic=d["uncertainty"]-d["resolution_raw"],
                             discrimination_slope=slope,bss_vs_clim=skill)
    if not n_boot or len(clusters)<2:
        return result
    rng = Random(seed)
    keys = sorted(clusters)
    samples = []
    for _ in range(n_boot):
        boot = [z for key in rng.choices(keys,k=len(keys)) for z in clusters[key]]
        base = sum(y for _,y in boot)/len(boot)
        total = 0.
        for _,h,k in partition(boot):
            rate = h/k
            total += k*(rate-base)**2 - (k*rate*(1-rate)/(k-1) if k>1 else 0)
        samples.append(total/len(boot))
    samples.sort()
    i = int(.025*(n_boot-1))
    return replace(result,res_star_ci95=(samples[i],samples[-1-i]))


def folds(rows, min_n=1):
    """Caller supplies Pacific date/resolved_on, or explicit historical week keys."""
    from datetime import date
    if type(min_n) is not int or min_n<1:
        raise ValueError("Invalid training floor")
    for r in rows:
        if any(date.fromisoformat(r[k]).isoformat()!=r[k] for k in ("date","resolved_on")):
            raise ValueError("Expected canonical ISO date")
        if date.fromisoformat(r["resolved_on"]) < date.fromisoformat(r["date"]):
            raise ValueError("Resolution before issue")
    for day in sorted({r["date"] for r in rows}):
        test = [i for i,r in enumerate(rows) if r["date"]==day]
        held = {rows[i]["event_id"] for i in test}
        train = [i for i,r in enumerate(rows) if r["date"]<day and r["resolved_on"]<day
                 and r["event_id"] not in held]
        if len(train)>=min_n:
            yield day,train,test


def walk_forward_pav(rows, key, min_n=20, bins=8):
    """Lock the PAV step function before each test date. Report held-out scores."""
    pairs = [(r[key],r["outcome"]) for r in rows]
    for p,y in pairs:
        check(p,y)
    scored, frozen = [], []
    for _,train,test in folds(rows,min_n):
        blocks = partition([pairs[i] for i in train])
        upper = [b[0] for b in blocks]
        for i in test:
            p,y = pairs[i]
            _,h,k = blocks[min(bisect_left(upper,p),len(blocks)-1)]
            frozen.append((h/k,y))
            scored.append((p,y))
    if not scored:
        return None
    def report(sample):
        return breakdown(sample,[min(bins-1,int(p*bins)) for p,_ in sample])
    return dict(training_only=len(rows)-len(scored),bins=bins,
                original=report(scored),prior_pav=report(frozen))
