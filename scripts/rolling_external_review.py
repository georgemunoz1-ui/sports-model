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


def review(rows):
    cells = defaultdict(list)
    exclusions = Counter()
    grid = defaultdict(list)
    seen = set()
    for r in rows:
        key = (r["league"], r["event"], r["market"], r["model"])
        if key in seen:
            raise ValueError(f"Duplicate event/product/model: {key}")
        seen.add(key)
        start = instant(r["start"])
        for source in ("price", "external"):
            ref = r[source]
            cell = (r["league"], r["market"], r["model"], source, ref["provider"])
            group = cells[cell]
            reason = None
            if instant(r["frozen"]) >= start:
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
            group.append((r["slate"], y, r["p"], native[0]-other[0], native[1]-other[1]))
            if source == "price" and r["point"] is not None:
                for weight in GRID:
                    center = (1-weight)*r["point"] + weight*r["line_center"]
                    grid[cell, weight].append(abs(r["actual"]-center))
    output = []
    for cell, group in sorted(cells.items()):
        output.append(dict(zip(("league","market","model","comparator","provider"), cell),
            matched_games=len(group), slates=len({a[0] for a in group}),
            observed_wins=sum(a[1] for a in group), expected_decisive_wins=sum(a[2] for a in group),
            brier=paired([(a[0],a[3]) for a in group]),
            log_loss=paired([(a[0],a[4]) for a in group]),
            exclusions={why:n for (k,why),n in exclusions.items() if k==cell},
            shrink_mae={str(w):mean(grid[cell,w]) for w in GRID if grid[cell,w]},
            shrink_games=len(grid.get((cell,0),[]))))
    return dict(scope="research diagnostics", delta="native minus comparator; lower favors native",
                inference="Event-weighted mean, CR1 slate-cluster SE; descriptive t. Approximate normal MDE, two-sided alpha .05, power .80. Single slate uncertainty null.",
                shrink="Market-line weights 0/.25/.5/.75/1, endpoints native/line. Diagnostic grid only; choose weights on earlier slates before holdout.",
                cells=output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slates", nargs="+", type=Path)
    args = parser.parse_args()
    records = [row for f in args.slates for row in json.loads(f.read_text())["rows"]]
    print(json.dumps(review(records), indent=2, allow_nan=False))
