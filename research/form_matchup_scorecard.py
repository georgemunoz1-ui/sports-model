"""Gather the eight hosted reports and verify coverage and member hashes before publication."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

from research.run_form_matchup_study import LEAGUES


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
    keys="league model season head status training_events evaluation_events paired_events evaluation_held price_pairs exact_lines metric baseline form defense combined delta interval_low interval_high".split()
    with (dest/"model-results.csv").open("w") as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction="ignore")
        w.writeheader()
        for ledger in ledgers.values():
            for r in ledger["evaluations"]:
                interval=r["delta"]["descriptive_95"] or (None,None)
                w.writerow(dict(r,**{k:r["arms"][k] for k in ("form","defense")},
                                delta=r["delta"]["delta"], interval_low=interval[0],interval_high=interval[1]))
    with (dest/"missing-model-inputs.csv").open("w") as f:
        w=csv.writer(f)
        w.writerow(["league","model_or_scope","dependency"])
        for league,ledger in ledgers.items():
            w.writerows((league,mid,reason) for mid,reason in ledger["unavailable_models"].items())
    return ledgers


if __name__=="__main__":
    build(Path(sys.argv[1]),Path(sys.argv[2]))
