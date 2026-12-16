#!/usr/bin/env python3
"""Audit the frozen October 7 replay only. No fitting, generation, registration or sampling.

Usage: python3 -B history.py PATH_TO_distribution_replay_20261007 FRESH_OUTPUT_DIR
Supply the study folder from commit fd3d7c8d415fe025a541918b323d1e0adbc6af41.
All files are created exclusively. This is a retrospective diagnostic of existing,
reconstructed evaluation rows. No training or calibration rows are scored.
"""
import argparse
import csv
from datetime import datetime
import gzip
import hashlib
import json
import math
from pathlib import Path
from statistics import fmean

PIN = "5b2749f86815584c714141dbca364c4214f3b001143bcf4bce398eff4a6fe8c9"
SPORTS = {"cfb": (714, "FULL_GAME_OT"), "nba": (1230, "FULL_GAME_OT"),
          "nhl": (1312, "FULL_GAME_OT_SO_PLUS_ONE"), "mls": (405, "REGULATION_90_STOPPAGE")}
ARMS = ["baseline", "conditional_scale", "calibrated"]
KEYS = {"cfb": (1, 2, 3, 6, 7, 8, 10, 14, 17, 21), "nba": (1, 2, 3, 4, 5, 6, 7, 10),
        "nhl": (1, 2, 3, 4), "mls": (0, 1, 2, 3)}
SHA = lambda b: hashlib.sha256(b).hexdigest()


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read(root, rel, pin):
    file = root / rel
    check(not file.is_symlink() and file.resolve().is_relative_to(root), rel)
    data = file.read_bytes()
    check(SHA(data) == pin, rel + " hash mismatch")
    return json.loads(gzip.decompress(data) if rel.endswith(".gz") else data)


def score(law, y):
    """Discrete CRPS by summing squared CDF errors over all unit steps, including gaps."""
    x, p = law["support"], law["masses"]
    check(type(y) is int and len(x) == len(p) > 0 and all(type(z) is int for z in x)
          and x == sorted(set(x)), "Invalid support or observed integer")
    check(all(type(v) in (float, int) and 0 <= v <= 1 for v in p)
          and abs(math.fsum(p) - 1) <= 1e-11, "Invalid masses")
    pmf = {k: v for k, v in zip(x, p) if v > 0}
    low, high = min(pmf), max(pmf)
    if law["league"] != "mls":
        check(0 not in pmf and y != 0, "Zero under two-way settlement")
    if law["product"] == "total":
        check(min(y, low) >= 0, "Negative total")
    m = pmf.get(y, 0.0)
    status = "supported" if m else ("below" if y < low else "above" if y > high else "internal_gap")
    err, prob, q05, q95 = 0.0, 0.0, None, None
    for z in range(min(y, low), max(y, high) + 1):
        prob += pmf.get(z, 0.0)
        if prob >= .05 and q05 is None:
            q05 = z
        if prob >= .95 and q95 is None:
            q95 = z
        if z < max(y, high):
            err += (prob - (z >= y)) ** 2
    return dict(observed=y, p_observed=m, support_status=status, support_min=low,
                support_max=high, crps=err, q05=q05, q95=q95, covered90=int(q05 <= y <= q95),
                width90=q95-q05, log_loss=-math.log(m) if m else "Inf",
                mean_error=math.fsum(k*v for k, v in pmf.items())-y), pmf


def calibration(tags, rows, pmfs, key):
    """Binary calibration-in-the-large. Each event contributes once per definition."""
    vals = [r["observed"] for r in rows]
    n = len(vals)
    lower = min(min(vals), min(map(min, pmfs)))
    upper = max(max(vals), max(map(max, pmfs)))
    def record(kind, k, pred, target, focus):
        e, a = math.fsum(pred), sum(target)
        return dict(**tags, event=kind, integer=k, n=n, expected_count=e, actual_count=a,
                    predicted_rate=e/n, actual_rate=a/n, actual_minus_predicted_pp=100*(a-e)/n,
                    binary_brier=fmean((p-y)**2 for p,y in zip(pred,target)), focus=int(focus))
    for k in range(lower, upper+1):
        yield record("equal", k, [p.get(k,0) for p in pmfs], [v==k for v in vals],
                     tags["product"]=="total" and k in key)
    if tags["product"] == "margin":
        for k in range(max(abs(lower), abs(upper))+1):
            yield record("absolute_margin_equal", k,
                         [p.get(k,0)+(p.get(-k,0) if k else 0) for p in pmfs],
                         [abs(v)==k for v in vals], k in key)
        yield record("home_margin_positive", 0,
                     [math.fsum(v for k,v in p.items() if k>0) for p in pmfs],
                     [v>0 for v in vals], False)
        if tags["league"] == "cfb":
            yield record("absolute_margin_3_or_7", "",
                         [math.fsum(p.get(k,0) for k in (-7,-3,3,7)) for p in pmfs],
                         [abs(v) in (3,7) for v in vals], True)


def digest_law(d):
    return SHA(json.dumps({k:v for k,v in d.items() if k!="distribution_sha256"},
                          sort_keys=True, separators=(",",":"), allow_nan=False).encode())


def study(root):
    portable = read(root, "portable_replay_manifest.json", PIN)
    orig = read(root, "manifest.json", portable["original_manifest_sha256"])
    results = read(root, "summary.json", orig["summary.json"])["results"]
    summaries, detail, integer = [], [], []
    for league, (n, horizon) in SPORTS.items():
        ids = None
        for product in (["margin"] if league == "cfb" else ["margin","total"]):
            stem = f"{league}/{product}_"
            path = stem+"frozen_distributions.json.gz"
            arms = read(root, path, portable["files"][path])
            label = results[league][product]
            check(len(arms) == 2 + int(label["calibration_status"]=="FITTED"), path)
            path2, path3 = stem+"cohort.json.gz", stem+"prediction_hashes.json.gz"
            base = read(root, path2, orig[path2])["evaluation"]
            cohort = {r["event_id"]:r for r in base}
            check(len(base)==len(cohort)==n and (ids is None or ids==cohort.keys()), "Cohort mismatch")
            ids = set(cohort)
            hashes = read(root, path3, orig[path3])
            check(len(hashes)==2*n, "Incomplete prediction hashes")
            baseline = {}
            for arm, group in zip(ARMS,arms):
                model = group[0]["distribution"]["model_id"]
                tags = dict(league=league, product=product, arm=arm, model_id=model, settlement=horizon)
                rows, pmfs, seen = [], [], set()
                for r in group:
                    d = r["distribution"]
                    pr = d["provenance"]
                    eid = pr["event_id"]
                    t = cohort[eid]
                    h = d["distribution_sha256"]
                    check(h == digest_law(d) and eid not in seen, eid+" law hash or duplicate")
                    seen.add(eid)
                    if arm == "calibrated":
                        check(pr["uncalibrated_distribution_sha256"]==baseline[eid],eid+" parent")
                    else:
                        check(hashes[model+":"+eid]==h,eid+" prediction hash")
                    if arm=="baseline":
                        baseline[eid]=h
                    check(d["model_id"]==model and d["league"]==t["league"]==league and
                          d["product"]==t["product"]==product and d["settlement"]==t["settlement"]==horizon,
                          eid+" identity")
                    check(all(r[k]==t[k] for k in ("observed","result_available_at","result_source_sha256","start_time_utc"))
                          and pr["parent_forecast_sha256"]==t["forecast_sha256"] and
                          pr["parent_model_id"]==t["parent_model_id"] and pr["cutoff"]==t["forecast_cutoff"]
                          and datetime.fromisoformat(pr["cutoff"]) < datetime.fromisoformat(r["start_time_utc"])
                          < datetime.fromisoformat(r["result_available_at"]),eid+" result or timing mismatch")
                    check(all(v is False for v in (d["action_authority"],d["prospective_grade_eligible"],
                          pr["market_input"],pr["joint_score_distribution"],t["historical_availability_proven"])),
                          eid+" scope")
                    stats, pmf = score(d,r["observed"])
                    rows.append(dict(**tags,event_id=eid,start_utc=r["start_time_utc"],block=r["block_id"],
                                     **stats,distribution_sha256=h,parent_sha256=t["forecast_sha256"],
                                     result_source_sha256=t["result_source_sha256"]))
                    pmfs.append(pmf)
                check(seen==ids and len(rows)==n,path+" event match")
                keys = KEYS[league] if product=="margin" else {"nhl":(4,5,6,7,8),"mls":(0,1,2,3,4,5),
                                                            "nba":(200,210,220,230,240,250)}[league]
                integer.extend(calibration(tags,rows,pmfs,keys))
                detail.extend(rows)
                count = lambda s: sum(r["support_status"]==s for r in rows)
                miss = n-count("supported")
                mean = lambda k: fmean(r[k] for r in rows)
                metric = dict(games=n,zero_probability_outcomes=miss,crps=mean("crps"),
                              central_90_interval_coverage=mean("covered90"),
                              central_90_interval_mean_width=mean("width90"))
                check(all(abs(v-label[arm][k])<1e-11 for k,v in metric.items()),path+" published metric mismatch")
                summaries.append(dict(**tags,**metric,missing_rate=miss/n,below=count("below"),
                   internal_gap=count("internal_gap"),above=count("above"),
                   exact_log_loss="Inf" if miss else mean("log_loss"),bias_law_minus_actual=mean("mean_error"),
                   mae_law_mean=fmean(abs(r["mean_error"]) for r in rows),
                   mean_mass_at_observed=mean("p_observed"),start_utc=min(r["start_utc"] for r in rows),
                   end_utc=max(r["start_utc"] for r in rows),calibration_status=label["calibration_status"],
                   frozen_file_sha256=portable["files"][path],cohort_sha256=orig[path2],prediction_file_sha256=orig[path3]))
    check(len(summaries)==15 and len(detail)==14528 and len({r["event_id"] for r in detail})==3661,"Study scope")
    return summaries, detail, integer


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root",type=Path)
    ap.add_argument("out",type=Path)
    args = ap.parse_args()
    root, out = args.root.resolve(), args.out.resolve()
    check(not out.is_relative_to(root),"Keep the study immutable")
    summary, rows, integer = study(root)
    files = {"history.csv":summary, "history_events.csv":rows, "history_integers.csv":integer,
             "history_keys.csv":[r for r in integer if r["focus"]],
             "history_missing.csv":[r for r in rows if not r["p_observed"]]}
    check(all(not (out/name).exists() for name in files),"Use fresh output paths")
    out.mkdir(parents=True,exist_ok=True)
    for name, records in files.items():
        with (out/name).open("x",newline="",encoding="utf-8") as dest:
            w = csv.DictWriter(dest, fieldnames=records[0].keys(),lineterminator="\n")
            w.writeheader()
            w.writerows(records)
        print(name,len(records),SHA((out/name).read_bytes()))


if __name__=="__main__":
    main()
