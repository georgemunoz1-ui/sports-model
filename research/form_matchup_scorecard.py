"""Gather the eight hosted reports and verify coverage and member hashes before publication."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

from research.run_form_matchup_study import LEAGUES


GUIDE = """All-model recent form and defense study

model-results.csv contains one row per model, evaluation period and forecast target. A zero paired
count identifies an unavailable comparison. Training uses only earlier dates. Each comparison
starts from that model's own winner probability, margin or total and fits three alternatives:
form, defense, and both with their interactions. Negative combined-minus-baseline deltas favor the
combined version. The descriptive 95% intervals cluster paired errors by ISO week. Common teams,
few weeks, previously examined seasons and multiple comparisons limit interpretation.

The p target uses binary Brier on decisive games, except MLS which uses three-class,
category-summed Brier including draws. Margin and total use mean absolute error in the sport's
scoring units. Repeated models, products and historical periods can cover the same events.

price-ranges.csv groups only after forecasts are fixed. Two-way winner bands describe the shorter
of the two market prices. MLS uses the shortest of the three decimal prices and requires all three
prices. Other groups use exact handicaps, totals or the selected side's quoted juice. Counts at a
line are retrospective arithmetic under the declared sport scope. They do not establish operator
refunds, live pricing or wagering returns. The sample of lines and the sample with paired prices
are recorded separately. The separate MLB closing-price series never supplies a missing entry
price.

missing-model-inputs.csv lists declared or registered identities lacking the matching source or
target in these periods, including entries limited to measurement. all-models.json records the
source scope, holds, evaluated identities, outcomes and market counts. Additional event forecasts,
individual feature inputs, exact prices, state, source pins and exclusions are in the per-league
artifacts on the same run.

All outputs are retrospective research, with live card and wager authority off.
"""


def build(source, dest):
    dest.mkdir(parents=True,exist_ok=False)
    ledgers = {}
    for league in LEAGUES:
        folder = source/league
        verified = json.loads((folder/"hashes.json").read_text())
        expected = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")
                          if p.is_file() and p.name!="hashes.json")
        if sorted(verified) != expected or any(sha256((folder/p).read_bytes()).hexdigest()!=v for p,v in verified.items()):
            raise ValueError(f"result archive drift for {league}")
        ledger=json.loads((folder/"model-coverage.json").read_text())
        if ledger["league"]!=league or ledger.get("live_card_active") is not False:
            raise ValueError("invalid league or publication state")
        keys=set()
        for r in ledger["evaluations"]:
            k=(r["model"],r["season"],r["head"])
            if (k in keys or r["evaluation_events"]!=r["paired_events"]+r["evaluation_held"]
                    or (r["status"]=="EVALUATED")!=bool(r["paired_events"])):
                raise ValueError(f"invalid coverage: {league} {k}")
            keys.add(k)
        ledgers[league]=ledger
    if len({v["code_sha"] for v in ledgers.values()})!=1:
        raise ValueError("runs do not share a single revision")
    (dest/"all-models.json").write_text(json.dumps(ledgers,sort_keys=True,indent=2)+"\n")
    keys="league model season head status training_events evaluation_events paired_events evaluation_held price_pairs additional_closing_pairs exact_lines metric baseline form defense combined delta interval_low interval_high".split()
    with (dest/"model-results.csv").open("w") as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction="ignore")
        w.writeheader()
        for ledger in ledgers.values():
            for r in ledger["evaluations"]:
                interval=r["delta"]["descriptive_95"] or (None,None)
                w.writerow(dict(r,**{k:r["arms"][k] for k in ("form","defense")},
                                delta=r["delta"]["delta"], interval_low=interval[0],interval_high=interval[1]))
    with (dest/"price-ranges.csv").open("w") as f:
        w = csv.writer(f)
        w.writerow(["league","model","fold","product","price series","group","band","arm","paired events",
                    "winner Brier","market Brier","wins","losses","line equalities","passes"])
        for league in LEAGUES:
            for filename in sorted((source/league).rglob("summary.json")):
                summary=json.loads(filename.read_bytes())
                fit=json.loads((filename.parent/"fit-and-coverage.json").read_bytes())
                head=fit["heads"][0]
                prefix=[league,fit["model_id"],fit["season"],head]
                if head=="p":
                    for key,label in (("moneyline_price_bands","adapter primary series"),
                                      ("separate_published_closing_prices","separate published closes")):
                        for band,cell in summary.get(key,{}).get("bands",{}).items():
                            for arm,stats in cell["arms"].items():
                                w.writerow(prefix+[label,"market favorite price",band,arm,cell["decisive"],
                                                   stats["brier"],cell["no_vig_brier"],None,None,None,None])
                    continue
                product="ats" if head=="margin" else "total"
                for band,cell in summary["line_bands"][product].items():
                    for arm,counts in cell["arms"].items():
                        w.writerow(prefix+["adapter primary series","handicap magnitude" if head=="margin" else "total line",
                                           band,arm,cell["events"],None,None,counts["win"],counts["loss"],counts["push"],counts["pass"]])
                for arm,bands in summary["selected_side_price_bands"][product].items():
                    for band,counts in bands.items():
                        w.writerow(prefix+["adapter primary series","selected-side price",band,arm,sum(counts.values()),
                                           None,None,counts["win"],counts["loss"],counts["push"],None])
    with (dest/"missing-model-inputs.csv").open("w") as f:
        w=csv.writer(f)
        w.writerow(["league","model_or_scope","dependency"])
        for league,ledger in ledgers.items():
            w.writerows((league,mid,reason) for mid,reason in ledger["unavailable_models"].items())
    (dest/"readme.txt").write_text(GUIDE)
    return ledgers


if __name__=="__main__":
    build(Path(sys.argv[1]),Path(sys.argv[2]))
