"""Descriptive postgame diagnostics for frozen comparisons, with no registry writes.

Input files are JSON arrays. Use the complete schedule as the pregame denominator.
Shared identity: league, event_id, start_utc, away, home. Pregame products map
ML, ATS and TOTAL to line (null for ML, home handicap for ATS), flagged (bool),
agreement (same/split/unknown across independent sources) and optional arms
control and council. Each arm has source_id (fixed version), cutoff_utc, issued_utc,
p [win,push,loss] on home or over, and optionally scores [away,home]. Missing
products or arms count against coverage. Flags must be frozen with the inputs.

Only ingest independently settled, full-game two-way markets with final status
FINAL, final_utc, integer scores [away,home] and settlements mapping products
to {line, result} in home/over W,P,L orientation. No three-way, split stakes,
regulation-only grading or reconstruction of missing settlements. Supply one
settlement convention per league and product. Changing the compared versions
requires a separate report. Pin the canonical pregame digest in a trusted archive
before start. Supplied timestamps by themselves cannot prove prior registration.
Main estimates average over games. The equal-slate sensitivity check weights
Pacific dates equally. Its standard error treats dates as independent clusters,
an assumption that can fail under serial dependence. No promotion is inferred.
"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, stdev
from zoneinfo import ZoneInfo

ARMS = ("control", "council")
MARKETS = ("ML", "ATS", "TOTAL")
IDENTITY = {"league", "event_id", "away", "home", "start_utc"}
PT = ZoneInfo("America/Los_Angeles")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def clock(value):
    require(isinstance(value, str), "UTC timestamp required")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(stamp.utcoffset() == timedelta(0), "UTC timestamp required")
    return stamp


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def digest(data):
    raw = json.dumps(data, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def index(rows, final=False):
    require(type(rows) is list, "expected an array")
    out = {}
    fields = {"final_utc", "status", "scores", "settlements"} if final else {"products"}
    for row in rows:
        require(type(row) is dict and set(row) == IDENTITY | fields, "game fields")
        for key in IDENTITY:
            val = row[key]
            require(isinstance(val, str) and val.strip() == val and val, "identity")
        key = row["league"], row["event_id"]
        require(key not in out and row["away"] != row["home"], "duplicate game or team")
        clock(row["start_utc"])
        products = row["settlements" if final else "products"]
        require(type(products) is dict and products.keys() <= set(MARKETS), "markets")
        out[key] = row
    return out


def check_line(product, value):
    if product == "ML":
        require(value is None, "ML line")
    else:
        require(number(value) and value * 2 % 1 == 0, "full/half lines only")
        require(product != "TOTAL" or value > 0, "total line")


def check_final(game, final):
    require(all(game[k] == final[k] for k in IDENTITY), "game mismatch")
    require(final["status"] == "FINAL" and
            clock(final["final_utc"]) > clock(game["start_utc"]), "invalid final")
    scores = final["scores"]
    require(type(scores) is list and len(scores) == 2 and
            all(type(x) is int and x >= 0 for x in scores), "final scores")
    for market, outcome in final["settlements"].items():
        require(type(outcome) is dict and set(outcome) == {"line", "result"}, "settlement")
        check_line(market, outcome["line"])
        # Cross-check the supplied label only. Missing settlements stay missing.
        diff = (sum(scores) - outcome["line"] if market == "TOTAL"
                else scores[1] - scores[0] + (outcome["line"] or 0))
        expected = "W" if diff > 0 else "L" if diff < 0 else "P"
        require(outcome["result"] == expected, "settlement mismatch")


def check_product(product, item, start, sources):
    require(type(item) is dict and {"line", "agreement", "flagged"} <= item.keys()
            <= {"line", "agreement", "flagged", *ARMS}, "unexpected product fields")
    check_line(product, item["line"])
    require(item["agreement"] in ("same", "split", "unknown") and
            type(item["flagged"]) is bool, "agreement or flag")
    clocks = {}
    for arm in ARMS:
        row = item.get(arm)
        if row is None:
            continue
        keys = {"source_id", "cutoff_utc", "issued_utc", "p"}
        require(type(row) is dict and keys <= row.keys() <= keys | {"scores"}, "arm fields")
        source = row["source_id"]
        require(isinstance(source, str) and source.strip() and
                sources.setdefault(arm, source) == source, "version drift")
        cutoff, issued = clock(row["cutoff_utc"]), clock(row["issued_utc"])
        require(cutoff <= issued < start, "forecast chronology")
        clocks[arm] = (cutoff, issued)
        p = row["p"]
        require(type(p) is list and len(p) == 3 and
                all(number(x) and 0 <= x <= 1 for x in p) and
                abs(sum(p) - 1) <= 1e-9, "W/P/L probabilities")
        if product != "ML" and item["line"] % 1:
            require(p[1] == 0, "push at half line")
        if "scores" in row:
            scores = row["scores"]
            require(type(scores) is list and len(scores) == 2 and
                    all(number(x) and x >= 0 for x in scores), "forecast scores")
    if len(clocks) == 2:
        require(sources["council"] != sources["control"], "identical source")
        require(clocks["control"][0] == clocks["council"][0] and
                clocks["control"][1] <= clocks["council"][1], "unmatched information clocks")
    return tuple(clocks)


def avg(values):
    return mean(values) if values else None


def choice(p):
    return 0 if p[0] > p[2] else 2 if p[2] > p[0] else None


def summarize(rows, arm, paired=True):
    hits, briers, losses, binaries = [], [], [], []
    bins = defaultdict(list)
    errors = defaultdict(list)
    zero = 0
    for _, item, outcome, scores in rows:
        row = item[arm]
        p = row["p"]
        y = "WPL".index(outcome)
        briers.append(sum((x - int(i == y)) ** 2 for i, x in enumerate(p)))
        if p[1] == 0 and y != 1:
            binaries.append((p[0] - int(y == 0)) ** 2)
        if p[y] == 0:
            zero += 1
        else:
            losses.append(-math.log(p[y]))
        bins[min(9, int(10 * p[0]))].append((p[0], int(y == 0)))
        eligible = ARMS if paired else (arm,)
        if y != 1 and all(choice(item[k]["p"]) is not None for k in eligible):
            hits.append(int(choice(p) == y))
        if all("scores" in item[k] for k in eligible):
            away, home = (x - f for x, f in zip(scores, row["scores"]))
            for key, e in (("away", away), ("home", home), ("margin", home - away),
                           ("total", home + away)):
                errors[key].append(e)
    return {
        "n": len(rows), "calls": len(hits), "correct": sum(hits),
        "errors": len(hits) - sum(hits), "accuracy": avg(hits),
        "binary_brier": avg(binaries) if len(binaries) == len(rows) else None,
        "brier_wpl_sum": avg(briers), "zero_mass": zero,
        "log_loss": "infinite" if zero else avg(losses),
        "home_or_over_reliability": [
            {"lower": i / 10, "n": len(v), "forecast": mean(x for x, _ in v),
             "observed": mean(y for _, y in v)} for i, v in sorted(bins.items())],
        "actual_minus_projected": {
            k: {"n": len(v), "bias": mean(v), "mae": mean(map(abs, v)),
                "rmse": math.sqrt(mean(x*x for x in v))}
            for k, v in errors.items()},
    }


def compare(rows):
    result = {arm: summarize(rows, arm) for arm in ARMS}
    deltas = {}
    for key in ("accuracy", "binary_brier", "brier_wpl_sum", "log_loss"):
        a, b = [result[arm][key] for arm in ARMS]
        deltas[key] = b - a if number(a) and number(b) else None
    errors = [result[arm]["actual_minus_projected"] for arm in ARMS]
    for key in sorted(errors[0].keys() & errors[1].keys()):
        for metric in ("mae", "rmse"):
            deltas[key + "_" + metric] = errors[1][key][metric] - errors[0][key][metric]
    result["council_minus_control"] = deltas
    return result


def slate_sensitivity(reports):
    """Use slate deltas rather than treating individual markets as replications."""
    out = {}
    for metric in ("accuracy", "brier_wpl_sum", "log_loss"):
        values = [report["council_minus_control"][metric] for report in reports.values()]
        sample = [x for x in values if x is not None]
        # Do not silently omit infinite log losses or slates with no valid comparison.
        complete = len(sample) == len(values)
        out[metric] = {
            "slates": len(values), "unscored": len(values) - len(sample),
            "mean_delta": avg(sample) if complete else None,
            "se_if_slates_independent": (stdev(sample) / math.sqrt(len(sample))
                                         if complete and len(sample) > 1 else None),
        }
    return out


def screening(control):
    """Only discretionary flags on settled baseline calls count as screens."""
    cells = defaultdict(lambda: [0, 0, 0, 0])
    for _, item, outcome, _ in control:
        p = item["control"]["p"]
        pick = choice(p)
        if pick is None or outcome == "P":
            continue
        bin_id = min(9, int(10 * p[pick]))
        miss = int("WPL".index(outcome) != pick)
        cells[bin_id][2*int(item["flagged"]) + miss] += 1

    def metrics(counts):
        correct, errors, flagged_correct, caught = counts
        flags, misses = flagged_correct + caught, errors + caught
        n = correct + errors + flags
        return dict(calls=n, flagged=flags, misses=misses, flagged_misses=caught,
                    flagged_correct=flagged_correct, precision=caught/flags if flags else None,
                    recall=caught/misses if misses else None,
                    retention=(n-flags)/n if n else None)
    counts = [sum(v[i] for v in cells.values()) for i in range(4)]
    return dict(overall=metrics(counts), by_probability=[
        dict(lower=i/10, **metrics(cells[i])) for i in sorted(cells)])


def evaluate(pregame, finals, expected_sha256=None):
    frozen = digest(pregame)
    if expected_sha256 is not None:
        require(frozen == expected_sha256, "pregame digest mismatch")
    schedule, outcomes = index(pregame), index(finals, True)
    require(outcomes.keys() <= schedule.keys(), "unscheduled final")
    groups = defaultdict(list)
    sources = defaultdict(dict)
    for key, game in sorted(schedule.items()):
        final = outcomes.get(key)
        if final is not None:
            check_final(game, final)
        start = clock(game["start_utc"])
        day = start.astimezone(PT).date().isoformat()
        for product in MARKETS:
            group = (key[0], product)
            item = game["products"].get(product)
            arms = () if item is None else check_product(product, item, start, sources[group])
            settlement = final["settlements"].get(product) if final else None
            if settlement and item:
                require(settlement["line"] == item["line"], "line mismatch")
            groups[group].append((day, item, settlement, final, arms))
    report = {}
    for group, games in sorted(groups.items()):
        league, product = group
        settled = [(day, item, s["result"], f["scores"])
                   for day, item, s, f, arms in games if s and arms]
        paired = [r for r in settled if all(r[1].get(k) for k in ARMS)]
        control = [r for r in settled if r[1].get("control")]
        by_day = defaultdict(list)
        for r in paired:
            by_day[r[0]].append(r)
        slates = {date: compare(by_day[date]) for date in sorted(by_day)}
        section = {
            "sources": sources[group], "scheduled": len(games),
            "finals": sum(f is not None for _, _, _, f, _ in games),
            "available": {a: sum(a in row[4] for row in games) for a in ARMS},
            "both_frozen": sum(len(row[4]) == 2 for row in games),
            "paired_settled": len(paired), "paired_pushes": sum(r[2] == "P" for r in paired),
            "paired": compare(paired),
            "screening": screening(control),
            "paired_by_slate_pt": slates,
            "equal_slate_sensitivity": slate_sensitivity(slates),
        }
        for key, values in (("flagged", (False, True)),
                            ("agreement", ("same", "split", "unknown"))):
            # Include frozen controls even if the council abstained.
            section[key] = {
                str(v).lower(): {
                    "control_including_abstentions": summarize(
                        [r for r in control if r[1][key] == v], "control", False),
                    "paired": compare([r for r in paired if r[1][key] == v])
                } for v in values if any(r[1][key] == v for r in control)}
        report.setdefault(league, {})[product] = section
    return {"pregame_sha256": frozen, "finals_sha256": digest(finals),
            "input_digest_matched": expected_sha256 is not None,
            "scope": "RESEARCH_ONLY", "weights_changed": False,
            "registered": False, "wagering": "OFF", "leagues": report}


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pregame", type=Path)
    parser.add_argument("finals", type=Path)
    parser.add_argument("--pregame-sha256")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    docs = [json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=unique)
            for p in (args.pregame, args.finals)]
    body = json.dumps(evaluate(*docs, args.pregame_sha256), allow_nan=False, sort_keys=True)
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            print(body, file=f)
    else:
        print(body)


if __name__ == "__main__":
    main()
