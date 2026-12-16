"""Hosted retrospective challenger. Run python shadow_history.py ROOT OUTPUT.csv.

ROOT is distribution_replay_20261007. Place history.py beside this file.
The reference is each frozen empirical distribution. Transfer 1% to a discrete
Laplace distribution centered on the rounded reference mean, conditioned on
legal integers. In CFB and NHL margins transfer another 4% to the specified
absolute margins, split by the reference's sign probabilities. All constants
are exploratory choices made after examining historical diagnostics. No tuning,
random draws, prospective validation, operational use or promotion.

Each output row is one binary event over the same games. Product CRPS and zero
counts repeat across key events. Do not pool them. Deltas are shadow minus
reference. Binary Brier uses one squared probability error per game.
"""
import argparse
import csv
from collections import defaultdict
from math import fsum, isfinite
import os
from pathlib import Path

import history


VERSION = "historical_integer_mixture.research.v1"
SMOOTH = .01
KEY_WEIGHT = .04
ATOMS = {"cfb": (3, 7), "nhl": (1,)}
# Fixed geometric decay ratios for margin and total, respectively.
RATIOS = {"cfb": (.94, None), "nba": (.93, .95), "nhl": (.65, .65), "mls": (.50, .60)}
EVENTS = {
    ("cfb", "margin"): ((3,), (7,), (3, 7), (2,), (8,)),
    ("nba", "margin"): ((1,), (2,), (3,)),
    ("nhl", "margin"): ((1,), (2,), (3,)),
    ("mls", "margin"): ((0,), (1,), (2,)),
    ("nba", "total"): ((200,), (210,), (220,), (230,), (240,), (250,)),
    ("nhl", "total"): ((4,), (5,), (6,), (7,), (8,)),
    ("mls", "total"): ((0,), (1,), (2,), (3,), (4,), (5,)),
}


def compare(league, product, pmf, observed):
    margin = product == "margin"
    ban_tie = margin and league != "mls"
    floor = None if margin else int(league != "mls")
    ratio = RATIOS[league][0 if margin else 1]
    center = round(fsum(x*p for x, p in pmf.items()))
    special = ATOMS.get(league, ()) if margin else ()
    extra = KEY_WEIGHT if special else 0.
    weight = 1 - SMOOTH - extra
    positive = fsum(p for x,p in pmf.items() if x>0)
    negative = fsum(p for x,p in pmf.items() if x<0)
    boost = {}
    for k in special:
        boost[k] = extra * positive / len(special)
        boost[-k] = extra * negative / len(special)

    # The unconditioned discrete Laplace PMF is c * ratio**abs(x-center).
    c = (1-ratio)/(1+ratio)
    if margin:
        z = 1-c*ratio**abs(center) if ban_tie else 1.
    else:
        history.check(center >= floor, "Illegal total center")
        z = 1-ratio**(center-floor+1)/(1+ratio)

    def mass(x):
        if (ban_tie and x == 0) or (not margin and x < floor):
            return 0.
        return (weight * pmf.get(x,0.) + boost.get(x,0.)
                + SMOOTH * c * ratio**abs(x-center) / z)

    # Evaluate squared CDF errors on the finite core. Outside it, the CDF
    # on the left and survival on the right are geometric, so their squared
    # sums are exact infinite series. Outcomes never set mixture parameters.
    bounds = [*pmf, *boost, center, observed]
    lo = min(*bounds, 0) if margin else floor
    hi = max(*bounds, 0)
    left = SMOOTH * ratio**(center-lo+1)/((1+ratio)*z) if margin else 0.
    right = SMOOTH * ratio**(hi-center+1)/((1+ratio)*z)
    crps = (left*left + right*right)/(1-ratio**2)
    cumulative = left
    for x in range(lo,hi):
        cumulative += mass(x)
        crps += (cumulative - int(x>=observed))**2
    history.check(abs(cumulative + mass(hi) + right - 1.) <= 1e-11
                  and isfinite(crps) and crps >= 0., "Invalid shadow law")
    return crps, mass


def evaluate(root):
    # This existing loader checks all archive pins, complete IDs, observed
    # results, timing, parent and law identities, and archived score summaries.
    _, rows, _ = history.study(root)
    checked = {(r["event_id"], r["product"]):r for r in rows if r["arm"]=="baseline"}
    portable = history.read(root,"portable_replay_manifest.json",history.PIN)
    for (league,product), events in EVENTS.items():
        path = f"{league}/{product}_frozen_distributions.json.gz"
        pin = portable["files"][path]
        group = history.read(root,path,pin)[0]
        n = len(group)
        games = []
        bins = defaultdict(list)
        for row in group:
            d = row["distribution"]
            base = checked.pop((d["provenance"]["event_id"],product))
            history.check(base["distribution_sha256"]==d["distribution_sha256"], "Pair mismatch")
            pmf = dict(zip(d["support"],d["masses"]))
            y = base["observed"]
            crps, mass = compare(league,product,pmf,y)
            games.append((base["crps"],crps,base["p_observed"]==0,mass(y)==0))
            for event in events:
                values = set(event)
                if product=="margin":
                    values.update(-k for k in event)
                bins[event].append((fsum(pmf.get(k,0.) for k in values),
                                    fsum(mass(k) for k in values), int(y in values)))
        a = fsum(g[0] for g in games)/n
        b = fsum(g[1] for g in games)/n
        za, zb = sum(g[2] for g in games),sum(g[3] for g in games)
        for event, pairs in bins.items():
            ba = fsum((p-y)**2 for p,q,y in pairs)/n
            bb = fsum((q-y)**2 for p,q,y in pairs)/n
            yield dict(league=league,product=product,settlement=d["settlement"],
                       reference=d["model_id"],challenger=VERSION,n=n,
                       event=("absolute_margin_" if product=="margin" else "total_")
                             +"_or_".join(map(str,event)),
                       reference_crps=a,shadow_crps=b,delta_crps=b-a,
                       reference_missing_n=za,shadow_missing_n=zb,
                       reference_missing_rate=za/n,shadow_missing_rate=zb/n,
                       reference_brier=ba,shadow_brier=bb,delta_brier=bb-ba,
                       reference_rate=fsum(p for p,q,y in pairs)/n,
                       shadow_rate=fsum(q for p,q,y in pairs)/n,
                       observed_rate=sum(y for p,q,y in pairs)/n,
                       frozen_sha256=pin,status="RETROSPECTIVE_DIAGNOSTIC_HOLD")
    history.check(not checked,"Unpaired baseline rows")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS")!="true":
        parser.error("Hosted GitHub Actions only")
    root = args.root.resolve()
    history.check(not args.output.resolve().is_relative_to(root),"Protect the archive")
    records = list(evaluate(root))
    with args.output.open("x",encoding="utf-8",newline="") as dest:
        writer = csv.DictWriter(dest,fieldnames=records[0].keys(),lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


if __name__=="__main__":
    main()
