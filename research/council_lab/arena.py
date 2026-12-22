"""Create a name-blind review packet from measured results and a separate key.

This hides labels in the reviewer copy. It cannot make authors forget prior
information or substantiate self-reported measurements. Use a separate reviewer.
"""
import argparse
import hashlib
import json
from pathlib import Path
from random import Random
from secrets import randbits


def packet(results, seed):
    reviewers = {}
    mapping = {}
    rng = Random(seed)
    for task, rows in sorted(results.items()):
        names = sorted(rows['metrics'])
        rng.shuffle(names)
        mapping[task] = {f'candidate-{i}': name for i,name in enumerate(names,1)}
        measures = {}
        for code,name in mapping[task].items():
            # Deltas to named reference models would reveal their identities.
            stats = rows['metrics'][name]
            measures[code] = {k: stats[k] for k in
                              ('brier','log_loss','hits','calls','bias','sharpness')}
        reviewers[task] = dict(decisions=rows['decisions'],equalities=rows['equalities'],
                               measurements=measures)
    return reviewers, mapping


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('results', type=Path)
    p.add_argument('out', type=Path)
    args = p.parse_args()
    raw = args.results.read_bytes()
    report = json.loads(raw)
    seed = randbits(128)
    review, names = packet(report['results'],seed)
    args.out.mkdir(parents=True, exist_ok=False)
    public = dict(source_sha256=hashlib.sha256(raw).hexdigest(),
                  status='UNTIMED_DIAGNOSTIC',metrics=review)
    data = (json.dumps(public,indent=2)+'\n').encode()
    (args.out/'review.json').write_bytes(data)
    private = dict(seed=seed, review_sha256=hashlib.sha256(data).hexdigest(),key=names)
    (args.out/'coordinator-only.json').write_text(json.dumps(private,indent=2)+'\n')


if __name__ == '__main__':
    main()
