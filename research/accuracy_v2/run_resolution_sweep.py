"""Paired descriptive audit. Never certify, register, select or change a model."""
import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date,timedelta
from decimal import Decimal
from math import isfinite
from pathlib import Path
from .candidate import gap
from .diagnostics import conditional_resolution
from .murphy_psl import murphy_decompose_psl, walk_forward_pav, check
from .resolution_attribution import leave_one_signal_in, market_increment


def load_rows(path, *, jsonl=False, nfl_weeks=False):
    groups = defaultdict(list)
    excluded = Counter()
    seen = set()
    with open(path,encoding="utf-8",newline="") as fh:
        for raw in (map(json.loads,fh) if jsonl else csv.DictReader(fh)):
            r = dict(raw)
            if str(r.get("outcome","")).strip().upper() in ("","PUSH","VOID","TIE","NONE"):
                excluded["non_decision"]+=1
                continue
            if r.get("market_prob") in (None,""):
                excluded["unpaired"]+=1
                continue
            for key in ("model_prob","market_prob","outcome","mu_mkt","sigma_ratio","hours_to_tip"):
                value = r.get(key)
                if value in (None,"","null","None"):
                    r[key] = None
                elif type(value) is bool or not isfinite(float(value)):
                    raise ValueError("Nonfinite or invalid field")
                else:
                    r[key] = float(value)
            for key in ("model_prob","market_prob"):
                check(r[key],r["outcome"])
            game = r["event_id"]
            cell = json.dumps([r.get(k) for k in ("league","market_type","model_id","model_version","settlement_id")])
            if not isinstance(game,str) or not game.strip() or (cell,game) in seen:
                raise ValueError("Unidentified game or unresolved revision")
            seen.add((cell,game))
            if nfl_weeks:
                match = re.fullmatch(r"(\d{4})_(\d{2})_[A-Z]+_[A-Z]+",game)
                if not match or r.get("league","NFL")!="NFL" or r.get("market_type","ML")!="ML":
                    raise ValueError("Expected NFL ML discovery IDs")
                year,week = map(int,match.groups())
                if not 1<=week<=18:
                    raise ValueError("Regular season weeks only")
                # Synthetic sortable week index, never a real event timestamp.
                r["date"]=r["resolved_on"]=(date(year,1,1)+timedelta(weeks=week-1)).isoformat()
            groups[cell].append(r)
    return groups,dict(excluded)


def band(r):
    d = gap(r["model_prob"],r["market_prob"])
    return "<4pp" if d<Decimal(".04") else ("4-<12pp" if d<Decimal(".12") else ">=12pp")


def sweep(rows,bins=8,min_n=20,n_boot=500):
    strata = dict(gap_band_pp=band,
                  spread_abs_floor3=lambda r: None if r["mu_mkt"] is None else int(abs(r["mu_mkt"])//3)*3,
                  sigma_ratio=lambda r: None if r["sigma_ratio"] is None else (
                      "<1" if r["sigma_ratio"]<1 else ("1-<1.2" if r["sigma_ratio"]<1.2 else ">=1.2")),
                  hours_floor12=lambda r: None if r["hours_to_tip"] is None else int(r["hours_to_tip"]//12)*12)
    surface = conditional_resolution(rows,strata,market_key="market_prob",bins=bins,min_n=min_n)
    cohorts = defaultdict(list)
    for r in rows:
        cohorts[band(r)].append(r)
    cohorts["all"] = rows
    details = {}
    for label,g in cohorts.items():
        entry = {}
        timed = all(r.get("date") and r.get("resolved_on") for r in g)
        for key in ("model_prob","market_prob"):
            pav = murphy_decompose_psl([r[key] for r in g],[r["outcome"] for r in g],
                                        [r["event_id"] for r in g],n_boot=n_boot)
            entry[key] = dict(descriptive_pav=asdict(pav),
                              prior_pav=walk_forward_pav(g,key,min_n,bins) if timed else None)
        entry["market_increment"] = market_increment(g,min_n,bins) if timed else None
        entry["build"] = leave_one_signal_in(g,{"native":lambda r:r["model_prob"]},
                                              bins=bins,min_n=min_n) if timed else None
        details[label] = entry
    return dict(surface=surface,cohorts=details)


def main(argv=None):
    p = argparse.ArgumentParser()
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv")
    source.add_argument("--jsonl")
    p.add_argument("--nfl-weeks",action="store_true")
    p.add_argument("--bins",type=int,default=8)
    p.add_argument("--min-n",type=int,default=20)
    p.add_argument("--n-boot",type=int,default=500)
    p.add_argument("--output",type=Path)
    args = p.parse_args(argv)
    groups,excluded = load_rows(args.csv or args.jsonl,jsonl=bool(args.jsonl),nfl_weeks=args.nfl_weeks)
    result = dict(status="DIAGNOSTIC_ONLY",official_units=0,action_authority=False,market_overlay=False,
                  qualification_eligible=False,excluded=excluded,n_boot=args.n_boot,seed=20261220,
                  ordering="UNTIMED_SEASON_WEEK_PROXY" if args.nfl_weeks else "INPUT_DATES_IF_PRESENT",
                  caveat="Marginal disagreement is not independent signal. PAV intervals are descriptive. "
                         "Only market_increment evaluates a fitted adjustment against the market.",
                  cells={k:sweep(g,args.bins,args.min_n,args.n_boot) for k,g in groups.items()})
    text = json.dumps(result,allow_nan=False,indent=2)
    if args.output:
        args.output.write_text(text+"\n",encoding="utf-8")
    else:
        print(text)
    return 0 if groups else 1


if __name__=="__main__":
    raise SystemExit(main())
