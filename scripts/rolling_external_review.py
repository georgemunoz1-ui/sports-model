"""Score frozen research rows against external forecasts and paired prices independently."""
import argparse
import json
import math
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import NormalDist, mean

GRID = (0, .25, .5, .75, 1)


def instant(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("Timezone required")
    return t


def scores(p, y):
    if not math.isfinite(p) or not 0 <= p <= 1:
        raise ValueError("Invalid decisive probability")
    # Symmetric clipping solely for finite log scores.
    q = min(1 - 1e-15, max(1e-15, p))
    return (p - y) ** 2, -math.log(q if y else 1 - q)


def paired(samples):
    n = len(samples)
    if not n:
        return dict(mean=None, se=None, t=None, mde=None)
    avg = mean(x for _, x in samples)
    sums = defaultdict(float)
    for day, x in samples:
        sums[day] += x - avg
    g = len(sums)
    se = math.sqrt(g / (g - 1) * sum(v*v for v in sums.values())) / n if g > 1 else None
    z = NormalDist()
    return dict(mean=avg, se=se, t=avg/se if se else None,
                mde=(z.inv_cdf(.975)+z.inv_cdf(.8))*se if se is not None else None)


def ensemble_holdout(samples):
    """Fit a convex probability blend on available earlier-slate results only."""
    days=defaultdict(list)
    for row in samples:
        days[row[0]].append(row)
    folds=[]
    for day,current in sorted(days.items()):
        cutoff=min(r[1] for r in current)
        past=[r for r in samples if r[0]<day and r[2]<=cutoff]
        if not past:
            continue
        weights=min(GRID, key=lambda w: (sum(((1-w)*a+w*b-y)**2 for _,_,_,a,b,y in past),w))
        results=[scores((1-weights)*a+weights*b,y) for _,_,_,a,b,y in current]
        folds.append(dict(slate=day, training_contracts=len(past), heldout_contracts=len(current),
                          weight_model_b=weights,brier=mean(x for x,_ in results),
                          log_loss=mean(y for _,y in results)))
    return folds


def model_comparisons(rows):
    """Compare models only on explicitly common as-of, outcome and settlement identities."""
    from itertools import combinations
    contracts = defaultdict(dict)
    for r in rows:
        # Legacy snapshots cannot supply missing settlement or common information cutoffs.
        if not all(r.get(k) for k in ("decision_cutoff", "settlement", "scope")) or r.get("phase") != "pregame":
            continue
        cutoff = instant(r["decision_cutoff"])
        if not instant(r["frozen"]) <= cutoff < instant(r["start"]) or r["grade"] not in ("W","L"):
            continue
        market,side,line = r["market"],r["side"],r["line"]
        y,p = int(r["grade"]=="W"),r["p"]
        scores(p,y)
        if market=="spread" and side in ("home","away"):
            if side=="away":
                line,p,y = -line,1-p,1-y
            side="home"
        elif market=="total" and side in ("over","under"):
            if side=="under":
                p,y=1-p,1-y
            side="over"
        # Keep named moneyline selections distinct (MLS includes a draw).
        key=(r["league"],market,r["settlement"],r["scope"],r["event"],instant(r["start"]),cutoff,side,line)
        if r["model"] in contracts[key]:
            previous, outcome, original = contracts[key][r["model"]]
            if abs(p - previous) > 1e-12 or y != outcome or r["slate"] != original["slate"]:
                raise ValueError("Conflicting equivalent contracts for model")
            continue
        contracts[key][r["model"]]=(p,y,r)
    groups=defaultdict(list)
    ensemble_samples=defaultdict(list)
    for key, forecasts in contracts.items():
        for a,b in combinations(sorted(forecasts),2):
            pa,ya,ra=forecasts[a]; pb,yb,rb=forecasts[b]
            if ya!=yb or ra["slate"]!=rb["slate"]:
                raise ValueError("Conflicting grades on identical contract")
            sa,sb=scores(pa,ya),scores(pb,yb)
            if ra.get("result_observed") and rb.get("result_observed"):
                available=max(instant(ra["result_observed"]),instant(rb["result_observed"]))
                if available>=key[5]:
                    ensemble_samples[key[:4]+(a,b)].append((ra["slate"],key[6],available,pa,pb,ya))
            groups[key[:4]+(a,b)].append((ra["slate"],ra["event"],sa[0]-sb[0],sa[1]-sb[1]))
    return [dict(zip(("league","market","settlement","scope","model_a","model_b"),key),
                 games=len({(day,event) for day,event,_,_ in v}),contracts=len(v),slates=len({r[0] for r in v}),
                 ensemble_holdout=ensemble_holdout(ensemble_samples[key]),
                 brier_a_minus_b=paired([(d,x) for d,_,x,_ in v]),
                 log_loss_a_minus_b=paired([(d,x) for d,_,_,x in v])) for key,v in sorted(groups.items())]


def review(rows):
    rows = list(rows)
    cells = defaultdict(list)
    exclusions = Counter()
    grid = defaultdict(list)
    errors = defaultdict(list)
    line_types = defaultdict(lambda: defaultdict(list))
    seen = set()
    for r in rows:
        key = (r["league"], r["event"], r["market"], r["model"], r["side"], r["line"],
               r.get("phase", "pregame"), r.get("settlement"), r.get("vintage"), r.get("scope"))
        if key in seen:
            raise ValueError(f"Duplicate event/product/model: {key}")
        seen.add(key)
        start = instant(r["start"])
        for source in ("price", "external"):
            ref = r[source]
            cell = (r["league"], r["market"], r["model"], source, ref["provider"],
                    r.get("phase","pregame"), r.get("settlement") or "unspecified", r.get("scope") or "research")
            group = cells[cell]
            reason = None
            if r.get("phase","pregame") != "pregame":
                reason = "live vintage excluded from pregame review"
            elif instant(r["frozen"]) >= start:
                reason = "late native forecast"
            elif ref["p"] is None:
                reason = "missing comparison"
            elif not ref["observed"] or instant(ref["observed"]) >= start:
                reason = "missing or late comparator clock"
            elif r["market"] != "moneyline" and ref["line"] != r["line"]:
                reason = "different line"
            elif r["grade"] not in ("W", "L"):
                reason = "nondecisive"
            if reason:
                exclusions[cell, reason] += 1
                continue
            y = int(r["grade"] == "W")
            native = scores(r["p"], y)
            other = scores(ref["p"], y)
            group.append((r["slate"], y, r["p"], native[0]-other[0], native[1]-other[1], r["event"], native, other))
            if r["market"]=="spread" and r["line"] is not None:
                line_type="underdog" if r["line"]>0 else "favorite" if r["line"]<0 else "pick_em"
                line_types[cell][line_type].append(y)
            if source == "price" and r["point"] is not None:
                errors[cell].append(r["point"]-r["actual"])
                for weight in GRID:
                    center = (1-weight)*r["point"] + weight*r["line_center"]
                    grid[cell, weight].append(abs(r["actual"]-center))
    output = []
    for cell, group in sorted(cells.items()):
        output.append(dict(zip(("league","market","model","comparator","provider","phase","settlement","scope"), cell),
            matched_contracts=len(group), matched_games=len({(a[0],a[5]) for a in group}),
            native_brier=mean(a[6][0] for a in group) if group else None,
            comparator_brier=mean(a[7][0] for a in group) if group else None,
            native_log_loss=mean(a[6][1] for a in group) if group else None,
            comparator_log_loss=mean(a[7][1] for a in group) if group else None, slates=len({a[0] for a in group}),
            observed_wins=sum(a[1] for a in group), expected_decisive_wins=sum(a[2] for a in group),
            brier=paired([(a[0],a[3]) for a in group]),
            log_loss=paired([(a[0],a[4]) for a in group]),
            exclusions={why:n for (k,why),n in exclusions.items() if k==cell},
            shrink_mae={str(w):mean(grid[cell,w]) for w in GRID if grid[cell,w]},
            point_bias=mean(errors[cell]) if errors[cell] else None,
            point_mae=mean(map(abs,errors[cell])) if errors[cell] else None,
            cover_by_line_type={t:dict(wins=sum(y),decisions=len(y)) for t,y in line_types[cell].items()},
            scoring_rules_disagree=(mean(v[3] for v in group)*mean(v[4] for v in group)<0) if group else None,
            shrink_games=len(grid.get((cell,0),[]))))
    return dict(scope="research diagnostics", delta="native minus comparator; lower favors native",
                inference="Contract-weighted mean, CR1 slate-cluster SE; descriptive t. Approximate normal MDE, two-sided alpha .05, power .80. Single slate uncertainty null.",
                shrink="Market-line weights 0/.25/.5/.75/1, endpoints native/line. Diagnostic grid only; choose weights on earlier slates before holdout.",
                cells=output, model_comparisons=model_comparisons(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slates", nargs="+", type=Path)
    args = parser.parse_args()
    records = [row for f in args.slates for row in json.loads(f.read_text())["rows"]]
    print(json.dumps(review(records), indent=2, allow_nan=False))
