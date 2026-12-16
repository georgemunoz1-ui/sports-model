"""Held marginal NHL opportunity study, paired against nhl_props outputs."""
import csv
import hashlib
import json
import os
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import numpy as np


def digest(data):
    return hashlib.sha256(data).hexdigest()


def key(name):
    return ''.join(c for c in unicodedata.normalize('NFKD', name.casefold()) if c.isalnum())


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write(path, rows):
    with path.open('x', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def club(box, team):
    side, = [s for s in ('homeTeam','awayTeam') if box[s]['abbrev'] == team]
    result = {}
    for group, players in box['playerByGameStats'][side].items():
        if group not in ('goalies','forwards','defense','defensemen'):
            continue
        role = 'defensemen' if group == 'defense' else group
        for p in players:
            minutes, seconds = map(int, p['toi'].split(':'))
            toi = minutes + seconds/60
            goalie = role == 'goalies'
            if not (p['starter'] if goalie else toi > 0):
                continue
            result[p['playerId']] = (role, toi, p['saves' if goalie else 'sog'],
                                     p['shotsAgainst'] if goalie else 0)
    return result


def simulate(row, history, reports):
    pid, role = int(row['player_id']), row['role']
    goalie = role == 'goalies'
    depth = 'defensemen' if goalie else role
    # Recent regulars absent twice in a row are a lagged proxy only.
    prior = [set(i for i,v in game.items() if v[0] == depth) for game in history]
    regular = {i for i in set.union(*prior[-7:-2]) if sum(i in g for g in prior[-7:-2]) >= 3}
    missing = (regular - prior[-1] - prior[-2]) - set(reports)
    known = {i for i,s in reports.items() if s == 'OUT' and i in set.union(*prior)}
    absent = (missing | known) - {pid}
    own, pool = [], []
    for j, game in enumerate(history):
        for i, v in game.items():
            if v[0] == role:
                pool.append((j,v))
                if i == pid:
                    own.append((j,v))
    if len(own) != int(row['n_history']):
        raise ValueError('History mismatch')
    n = int(row['draws'])
    seed = int(digest(('ice-v1/' + row['seed']).encode())[:15],16)
    rng = np.random.Generator(np.random.PCG64(seed))
    # Favor observed opportunity in similar availability contexts. Cap joint tilt.
    selection = pool if goalie else own
    weights = np.array([(2 if j >= len(history)-5 else 1) *
                        0.5**min(2,len(absent & prior[j])) for j,v in selection])
    sampled = rng.choice(len(selection), size=n, p=weights/weights.sum())
    toi = np.array([v[1] for j,v in selection])[sampled]
    if goalie:
        # Resample complete starter workload, including early exits, then simulate saves.
        exposure = np.array([v[3] for j,v in selection])[sampled]
        team_rate = sum(v[2] for j,v in pool)/max(1,sum(v[3] for j,v in pool))
        rate = (sum(v[2] for j,v in own)+150*team_rate)/(sum(v[3] for j,v in own)+150)
        counts = rng.binomial(exposure, rate)
    else:
        exposure = toi
        team_rate = sum(v[2] for j,v in pool)/sum(v[1] for j,v in pool)
        rate = (sum(v[2] for j,v in own)+60*team_rate)/(sum(v[1] for j,v in own)+60)
        counts = rng.poisson(rate*exposure)
    extras = dict(seed=seed, draws=n, mean_toi=float(toi.mean()), opportunity=float(exposure.mean()),
                  rate=rate, known_out_ids=sorted(known-{pid}), proxy_missing_ids=sorted(missing-{pid}),
                  context_games=sum(not (g & absent) for g in prior))
    return counts, extras


def run(out: Path):
    if os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('Hosted only')
    opened = datetime.now(timezone.utc)
    manifest = json.loads((out/'nhl_manifest.json').read_text())
    sources = out/'sources'
    trial = read(out/'backtest_details.csv')
    live = read(out/'rows.csv')
    lock = min(datetime.fromisoformat(r['start_utc']) for r in live)
    if opened >= lock or len({r['event'] for r in live}) != 4:
        raise ValueError('NHL pregame coverage')
    paths = [out/p for p in ('nhl_manifest.json','backtest_details.csv','rows.csv')]
    history = {}
    for team, ids in manifest['windows'].items():
        games = []
        for number in ids:
            path = sources/f'gamecenter_{number}_boxscore.json'
            paths.append(path)
            box = json.loads(path.read_text())
            if box['id'] != number:
                raise ValueError('Box identity')
            games.append((datetime.fromisoformat(box['startTimeUTC']),club(box,team)))
        history[team] = games

    def prior(row):
        cutoff = datetime.fromisoformat(row['start_utc'])
        games = [g for t,g in history[row['team']] if t < cutoff]
        if len(games) < 12:
            raise ValueError('Short history')
        return games

    details = []
    for r in trial:
        counts, extra = simulate(r, prior(r), {})
        d = {k:r[k] for k in ('event','team','player_id','market','line','start_utc','actual','status')}
        d.update(baseline=r['mean'], adjusted=float(counts.mean()), baseline_over=r['over'],
                 over=float(np.mean(counts > float(r['line']))), **extra)
        scores = {}
        if r['status'] == 'scored':
            y = int(r['actual'])
            cdf = np.bincount(counts, minlength=y+1).cumsum()/len(counts)
            err = d['adjusted'] - y
            scores = dict(mae=abs(err), mse=err**2, brier=(d['over']-int(y>float(r['line'])))**2,
                          crps=float(np.sum((cdf-(np.arange(len(cdf))>=y))**2)))
        for metric in ('mae','mse','brier','crps'):
            d['baseline_'+metric] = r[metric]
            d['adjusted_'+metric] = scores.get(metric)
        details.append(d)
    summary = []
    for market in sorted({r['market'] for r in details}):
        candidates = [r for r in details if r['market']==market]
        valid = [r for r in candidates if r['status']=='scored']
        entry = dict(market=market, line=candidates[0]['line'], n=len(valid),
                     games=len({r['event'] for r in valid}), void=len(candidates)-len(valid))
        for metric in ('mae','brier','crps','mse'):
            for prefix in ('baseline_', 'adjusted_'):
                values = [float(r[prefix+metric]) for r in valid]
                value = float(np.mean(values)) if values else None
                if metric == 'mse':
                    entry[prefix+'rmse'] = None if value is None else value**0.5
                else:
                    entry[prefix+metric] = value
        summary.append(entry)
    write(out/'paired_details.csv',details)
    write(out/'paired.csv',summary)

    status = out/'nhl_status.csv'
    paths.append(status)
    reports = {t:{} for t in history}
    names = {}
    unresolved = []
    for t in history:
        path = sources/f'roster_{t}_current.json'
        paths.append(path)
        for group in json.loads(path.read_text()).values():
            if isinstance(group,list):
                for p in group:
                    name = p['firstName']['default']+' '+p['lastName']['default']
                    names.setdefault((t,key(name)),set()).add(p['id'])
    for r in read(status):
        t = r['team'].strip()
        ids = names.get((t,key(r['player'])),set())
        s = r['status'].strip().upper()
        if len(ids)!=1 or s not in ('OUT','BACKUP','STARTER','PROJECTED'):
            unresolved.append(r)
            continue
        i, = ids
        if reports[t].get(i,s) != s:
            unresolved.append(r)
            reports[t][i] = 'CONFLICT'
        else:
            reports[t][i] = s
    folder = out/'ice_samples'
    folder.mkdir()
    rows = []
    for r in live:
        team = r['team']
        pid = int(r['player_id'])
        s = reports[team].get(pid,'UNVERIFIED')
        goalie = r['role']=='goalies'
        reason = 'HOLD | conditional on '+('starting' if goalie else 'positive ice time')
        if s in ('OUT','BACKUP','CONFLICT') or (goalie and s!='STARTER' and 'STARTER' in reports[team].values()):
            reason += ' | counterfactual only'
        counts, extra = simulate(r, prior(r), reports[team])
        q10,q50,q90 = np.quantile(counts,[.1,.5,.9],method='inverted_cdf')
        path = folder/f"{r['event'].split(':')[1]}_{pid}.npz"
        np.savez_compressed(path, counts=counts.astype('<i4'))
        d = {k:r[k] for k in ('event','team','player_id','player','market','line')}
        d.update(baseline=r['mean'], adjusted=float(counts.mean()), over=float(np.mean(counts>float(r['line']))),
                 status=s, reason=reason, baseline_over=r['over'], q10=q10,q50=q50,q90=q90,
                 start_utc=r['start_utc'],sample_sha256=digest(path.read_bytes()), **extra)
        rows.append(d)
    write(out/'adjusted.csv',rows)
    completed = datetime.now(timezone.utc)
    if completed >= lock:
        raise ValueError('Crossed lock')
    receipt = dict(opened_utc=opened.isoformat(),completed_utc=completed.isoformat(),
                   code_sha256=digest(Path(__file__).read_bytes()),numpy=np.__version__,
                   files={str(p.relative_to(out)):digest(p.read_bytes()) for p in
                          paths+[out/'paired.csv',out/'paired_details.csv',out/'adjusted.csv']},
                   mapped_reports=reports,unresolved=unresolved,
                   scope='HOLD. Conditional marginals only. Current roster exact normalized name match. '
                   'Unknown availability remains unknown. No start or appearance probability. '
                   'PCG64 seeded per row. Last five club games get double weight. Each absent same-group '
                   'peer present historically halves that game weight up to two peers. Goalies use defense. '
                   'Skater Poisson per resampled own minute, 60 role minutes shrinkage. Goalie binomial per '
                   'club starter shots faced, 150 shot shrinkage. No causal or matchup claim.',
                   paired='Original expanding folds, previous games only. Missed last two after 3+ of five '
                   'preceding games is a proxy, not verified absence. No current reports or roster in replay. '
                   'Same matching appearances. Current report increment untested. Retrospective boxes, '
                   'correlated rows, generic lines, no qualification.')
    (out/'ice_receipt.json').write_text(json.dumps(receipt,indent=2))
