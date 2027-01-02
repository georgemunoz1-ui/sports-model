"""Research-only historical paired-score replay. No native or official forecast credit."""
from pathlib import Path
import sys
from datetime import datetime, timedelta
from time import perf_counter_ns
import json
import numpy as np
from scripts import slate_draws as d
from scripts import slate_panels as panels


def split(rows):
    ordered = sorted(rows, key=lambda k:(rows[k][5], k))
    if len(rows) < 40:
        raise ValueError('Insufficient completed games')
    boundary = d.stamp(rows[ordered[int(.8 * len(rows))]][5])
    train = {k:rows[k] for k in ordered if d.stamp(rows[k][5]) < boundary-timedelta(hours=48)}
    test = [k for k in ordered if d.stamp(rows[k][5]) >= boundary][:32]
    return boundary, train, test


def replay(lg, rows, root):
    boundary, history, test = split(rows)
    members = {t for r in history.values() for t in r[:2]}
    predict = d.fit(lg, list(history.values()), members)
    digest = d.sha(d.packed(history))
    folder = root / lg
    folder.mkdir()
    report = dict(train=digest, train_size=len(history), split=boundary.isoformat(),
                  sample='first 32 at/after 80% boundary, training starts embargoed 48h',
                  results=[], skipped={}, historical_availability_proven=False)
    for key in test:
        h,a,_,_,neutral,start = rows[key]
        g = dict(id=key,league=lg,hid=h,aid=a,neutral=neutral,start=start)
        try:
            center,pool,_,_ = predict(g)
        except ValueError as exc:
            report['skipped'][key] = str(exc)
            continue
        p = d.tilt(pool,center)
        seed = int(d.sha(d.packed([g,digest,d.VERSION,d.N]))[:16],16)
        times = []
        for rep in range(3):
            timings = {}
            for fast in ((0,1) if rep%2==0 else (1,0)):
                t = perf_counter_ns()
                if fast:
                    ii = d._sample_indices(p,seed,d.N)
                    scores = pool.take(ii,axis=0)
                else:
                    ii = np.random.default_rng(seed).choice(len(p),size=d.N,p=p)
                    scores = pool[ii]
                timings[fast] = perf_counter_ns()-t
                if rep == 0 and not fast:
                    reference = scores.copy()
                    indices = ii.copy()
                if not np.array_equal(ii,indices) or not np.array_equal(scores,reference):
                    raise AssertionError('draw mismatch')
            times.append([timings[0],timings[1]])
        visual = panels.bundle(*scores.T,None,None)
        if visual['n']!=150000:
            raise AssertionError('incomplete draws')
        path = folder/(key+'.npy')
        np.save(path, scores, allow_pickle=False)
        check = np.load(path,allow_pickle=False)
        if check.shape!=(150000,2) or not np.array_equal(check,reference):
            raise AssertionError('readback mismatch')
        x,y = check.T
        mass = [int(np.sum(x>y)),int(np.sum(x==y)),int(np.sum(x<y))]
        if sum(mass)!=d.N or mass!=[sum(w for i,j,w in visual['pairs'] if (i>j)-(i<j)==v) for v in (1,0,-1)]:
            raise AssertionError('settlement mismatch')
        report['results'].append(dict(id=key,seed=seed,shape=check.shape,
            sha256=d.sha(path.read_bytes()), ml_counts=mass, projected=[x.mean(),y.mean()],
            times_ns=times,final=rows[key][2:4]))
    d.record(folder/'metrics.json',report)
    print('REPLAY',lg,len(report['results']),'held',len(report['skipped']),flush=True)
    return len(report['results'])


if __name__ == '__main__':
    root = Path(sys.argv[1])
    b = (root/'history.json').read_bytes()
    meta = json.loads((root/'provenance.json').read_bytes())
    if d.sha(b)!=meta['history_sha256'] or d.N!=150000:
        raise ValueError('source/count')
    summary = {}
    for lg,rows in json.loads(b).items():
        try:
            if lg in ('FBS','FCS') and meta['football']['scope']!='BOTH_TEAMS_SAME_DIVISION_2024':
                raise ValueError('unverified division')
            summary[lg] = replay(lg,rows,root)
        except ValueError as exc:
            summary[lg] = str(exc)
    print('SUMMARY',summary)
    if set(summary)!=set(d.PATHS) or not all(isinstance(x,int) and x>0 for x in summary.values()):
        raise SystemExit('incomplete coverage')
