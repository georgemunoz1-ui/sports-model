"""Shadow policy replay only. Historical workload thresholds are not prices."""
import collections
import csv
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
from statistics import NormalDist
import subprocess
import zipfile

import numpy as np

SOURCE_ID = 17011829504
SOURCE_SHA = '5558b683753e8bd5ec25e3ef45eb6a7c2ac7c1cdae696c3ded5cd96adee6dfee'
OUT = Path('out/exposure')
METRICS = ['accuracy', 'expected_accuracy', 'brier_class_sum', 'log_loss', 'crps_stat_units', 'central80', 'central90']


def cap(rows, *, script_cap=1, one_per_game=True):
    """One highest-z row per player first. Then enforce all applicable
    preassigned game-script groups, never relaxing an existing event cap.
    A missing script gets a conservative event-wide group. Input must be
    prefiltered by the upstream eligibility gate, with no outcomes.
    """
    if type(script_cap) is not int or script_cap < 1 or type(one_per_game) is not bool:
        raise ValueError('invalid cap')
    by_player = {}
    seen = set()
    for r in rows:
        key = tuple(r[k] for k in ['league','event','player_id','market'])
        if not all(isinstance(k,str) and k.strip() for k in key) or key in seen:
            raise ValueError('missing or duplicate identity')
        seen.add(key)
        score = r['z_score']
        if type(score) not in (int,float) or not math.isfinite(score):
            raise ValueError('invalid z_score')
        player = key[0],key[2]
        rank = (-score, key)
        if player not in by_player or rank < by_player[player][0]:
            by_player[player] = rank, r
    counts = collections.Counter()
    games = collections.Counter()
    kept = []
    for (_, key), r in sorted(by_player.values()):
        event = key[:2]
        scripts = r.get('scripts') or ['ALL']
        if not isinstance(scripts,(tuple,list)) or not all(isinstance(s,str) and s.strip() for s in scripts):
            raise ValueError('invalid script')
        groups = {(event,s) for s in scripts}
        if one_per_game and games[event]:
            continue
        if counts[event,'ALL'] >= script_cap or ('ALL' in scripts and games[event] >= script_cap):
            continue
        if any(counts[g]+counts[event,'ALL'] >= script_cap for g in groups if g[1]!='ALL'):
            continue
        kept.append(r)
        games[event] += 1
        counts.update(groups)
    return kept


def load():
    data = subprocess.check_output(['curl','-fsSL','--retry','2','--max-time','90',
        '-H','Authorization: Bearer '+os.environ['GH_TOKEN'],
        f'https://api.github.com/repos/georgemunoz1-ui/sports-model/actions/artifacts/{SOURCE_ID}/zip'])
    if hashlib.sha256(data).hexdigest() != SOURCE_SHA:
        raise ValueError('prior hosted player history digest mismatch')
    archive = zipfile.ZipFile(io.BytesIO(data))
    hist = json.loads(gzip.decompress(archive.read('historical_histograms.json.gz')))
    records = []
    for f in ['historical_support.csv','historical_unscored.csv']:
        for r in csv.DictReader(io.StringIO(archive.read(f).decode('utf-8-sig'))):
            if r['arm']=='baseline':
                records.append(r)
    if len(records)!=7176+1032+1768:
        raise ValueError('coverage mismatch')
    return records, hist


def evaluate(r, hist):
    if not r['actual']:
        return None
    key = '/'.join(r[k] for k in ['league','event','player_id','market','arm'])
    d = hist[key]
    counts = np.array(d['counts'])
    x = d['min']+np.arange(len(counts))
    if counts.sum()!=int(r['n']) or np.any(counts<0):
        raise ValueError('invalid support')
    cdf = np.cumsum(counts)/counts.sum()
    y = int(r['actual'])
    line = float(r['line'])
    p = float(r['p_over'])
    if not (0 <= p <= 1 and line % 1 == .5):
        raise ValueError('invalid probability or line')
    hit = y > line
    low = max(0,x[0]-y)
    high = max(0,y-x[-1])
    crps = float(low+high+np.square(cdf-(x>=y)).sum())
    def covered(q):
        lo,hi = x[np.searchsorted(cdf,[q,1-q])]
        return int(lo<=y<=hi)
    return [float(hit==(p>.5)),max(p,1-p),2*(p-hit)**2,
            -math.log(max(1.e-12,p if hit else 1-p)),crps,covered(.10),covered(.05)]


def replay(league, records, hist):
    # Predeclared policy on existing earlier-only folds. No outcome, workload
    # status or line movement passed into the selector. No replacement for DNP.
    games = collections.defaultdict(list)
    lookup = {}
    for r in records:
        if r['league']!=league:
            continue
        a = {k:r[k] for k in ['league','event','player_id','market']}
        k = (r['event'],r['player_id'],r['market'])
        if k in lookup:
            raise ValueError('duplicate market')
        lookup[k] = r
        raw = float(r['p_over'])
        if raw==.5:
            continue
        if not 0<=raw<=1:
            raise ValueError('probability')
        a['z_score'] = NormalDist().inv_cdf(min(1-1e-12,max(raw,1-raw)))
        a['scripts'] = ['common_game_state']
        games[a['event']].append(a)
    log = []
    pairs = []
    omitted = collections.Counter()
    for game,group in sorted(games.items()):
        arms = {'all':group,'one_per_player':cap(group,script_cap=len(group),one_per_game=False),
                'bounded':cap(group)}
        averages = []
        for arm,selected in arms.items():
            values = []
            for item in selected:
                score = evaluate(lookup[game,item['player_id'],item['market']],hist)
                if score is None:
                    omitted[arm] += 1
                    continue
                values.append(score)
            entry = dict(event=game,arm=arm,retained=len(selected),resolved=len(values))
            if values:
                mean = np.mean(values,axis=0)
                entry.update(dict(zip(METRICS,mean)))
                averages.append(mean)
            log.append(entry)
        if len(averages)==3:
            pairs.append(averages)
    with (OUT/(league+'.csv')).open('x',newline='') as f:
        writer = csv.DictWriter(f,['event','arm','retained','resolved',*METRICS])
        writer.writeheader()
        writer.writerows(log)
    if not pairs:
        return {'status':'NO_MATCHED_EVENTS'}
    a = np.array(pairs)
    delta = a[:,2]-a[:,0]
    rng = np.random.default_rng(170126)
    reps = np.array([delta[rng.integers(len(delta),size=len(delta))].mean(0) for _ in range(4000)])
    lo,hi = np.quantile(reps,[.025,.975],axis=0)
    return dict(fixtures=len(games), complete_pairs=len(a), missing_workloads=dict(omitted),
                paired={m:dict(all=float(v[0]),one_per_player=float(v[1]),bounded=float(v[2]),
                               delta=float(v[2]-v[0]),ci95=[float(lo[j]),float(hi[j])])
                        for j,(m,v) in enumerate(zip(METRICS,a.mean(0).T))},
                status='HOLD', eligible_for_promotion=False)


def main():
    if os.environ.get('GITHUB_ACTIONS')!='true':
        raise RuntimeError('hosted only')
    OUT.mkdir(exist_ok=True,parents=True)
    records,hist = load()
    result = dict(shadow_only=True,official_units=0,action_authority=False,
        artifact_id=SOURCE_ID,artifact_sha256=SOURCE_SHA,
        scenario='All props in a game share one script. Max one per athlete, script and event.',
        limitations=('Earlier chronological folds reused for engineering only. No untouched qualification. '
        'Historical selector z is unavailable. Rank by inverse normal of directional confidence, '
        'with exact ties excluded. Bootstrap matched fixtures. This measures a change in selected '
        'composition, not probability recalibration. CRPS across unlike statistics is descriptive only. '
        'No screened Dec 17 player input in historical archive. No wagers or promotion.'),
        folds={l:replay(l,records,hist) for l in ['NBA','NHL','NFL']})
    (OUT/'diagnostic.json').write_text(json.dumps(result,allow_nan=False,indent=2))
    print(json.dumps(result,allow_nan=False))


if __name__=='__main__':
    main()
