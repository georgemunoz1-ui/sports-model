"""Offline research only. Run python replay.py --archive DIR --out NEW_DIR."""
import argparse
import csv
import hashlib
import io
import itertools
import json
import math
import random
import statistics as st
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
if __package__:
    from .blind import Switch
    from .planner import Planner, Route
else:
    from blind import Switch
    from planner import Planner, Route

PINS = {
    'qb': ('data/nfl/qb_margin_v1/fit_02/qb_oof_predictions.csv', 'qb_oof_predictions.csv',
           '9f1fdd0e7f0fbec6ac2ed6e0f70150e299ef753bdf352f5f46c89bda13ef8b4d'),
    'market': ('data/research/cross_sport/sources/nflverse_reg_2023_2025.csv', 'nflverse.csv',
               'fa0dd06dee3d1397b33bc5986827a47658e54d1775a12165e44ca5b2e926400d')}
MARKETS = ('moneyline', 'spread', 'total')


def digest(b):
    return hashlib.sha256(b).hexdigest()


def acquire(root, archive):
    """Same immutable inputs via either location. Receipt = actual pinned bytes."""
    paths, data, log = {}, {}, {}
    routes = []
    for key, (rel, local, _) in PINS.items():
        for mode, path in [('repo', root / rel), ('archive', archive / local)]:
            route = Route(mode + '_' + key, key)
            paths[route.name] = path
            routes.append(route)
    regimes = [(0.5, {r.name: .96 if r.name.startswith(mode) else .4 for r in routes})
               for mode in ('repo', 'archive')]

    def verify(route, raw):
        log[route.name] = digest(raw)
        if log[route.name] != PINS[route.gives][2]:
            return False
        data[route.gives] = list(csv.DictReader(io.StringIO(raw.decode())))
        return True

    receipt = Planner(routes, PINS, 4, regimes).run(lambda r: paths[r.name].read_bytes(), verify)
    receipt['observed_hashes'] = log
    return data, receipt


class Teams:
    """Independent score-only online location model. No QB or price input."""
    def __init__(self):
        self.strength = defaultdict(float)
        self.tempo = defaultdict(float)

    def offseason(self):
        for table in (self.strength, self.tempo):
            for k in table:
                table[k] *= .6

    def predict(self, away, home):
        return (1.5 + self.strength[home] - self.strength[away],
                45 + self.tempo[home] + self.tempo[away])

    def update(self, away, home, dm, dt):
        for team, sign in ((home, 1), (away, -1)):
            self.strength[team] += sign * .08 * max(-21, min(21, dm))
            self.tempo[team] += .055 * max(-24, min(24, dt))


def freeze(qb):
    """Keep a whole week's labels sealed until all forecasts are fixed."""
    teams, switch, errors, frozen = Teams(), Switch(), defaultdict(list), {}
    season, seen = None, set()
    for block, games in itertools.groupby(sorted(qb, key=lambda r: r['game_id']),
                                          lambda r: r['game_id'][:7]):
        if season != block[:4]:
            teams.offseason()
            season = block[:4]
        pending = []
        for g in games:
            key = g['game_id']
            year, week, away, home = key.split('_')
            if (key in seen or int(year) != int(g['season']) or int(week) != int(g['week'])
                    or g['arm'] != 'qb' or home == away):
                raise ValueError('inconsistent forecast identity ' + key)
            seen.add(key)
            p = float(g['p_home'])
            ref = (float(g['pred_margin']), float(g['pred_total']))
            team = teams.predict(away, home)
            if int(season) >= 2023:
                frozen[key] = dict(reference=ref, independent=team, p=p,
                                   switch=switch.predict(dict(event_id=key, p=p)))
            pending.append((key, away, home, g, p, ref, team))
        for key, away, home, g, p, ref, team in pending:
            m, t = float(g['home_margin']), float(g['total_points'])
            if int(season) < 2023:
                for name, pair in [('reference', ref), ('independent', team)]:
                    errors[name, 0].append(m - pair[0])
                    errors[name, 1].append(t - pair[1])
            elif m != 0:
                switch.observe(dict(event_id=key, p=p, y=int(m > 0)))
            teams.update(away, home, m - team[0], t - team[1])
    return frozen, {k: sorted(v) for k, v in errors.items()}


def settle(center, errors, line):
    """Win / equality / loss after rounding projected result to nearest integer."""
    low = bisect_left(errors, math.ceil(line) - .5 - center)
    high = bisect_left(errors, math.floor(line) + .5 - center)
    return ((len(errors)-high)/len(errors), (high-low)/len(errors), low/len(errors))


def implied(odds):
    a = float(odds)
    if not math.isfinite(a) or abs(a) < 100:
        raise ValueError('invalid American odds')
    return 100/(100+a) if a > 0 else a/(a-100)


def replay(qb, markets):
    frozen, err = freeze(qb)
    finals = {g['game_id']: (float(g['home_margin']), float(g['total_points'])) for g in qb}
    output, seen = [], set()
    for r in markets:
        key, product = r['game_id'], r['market']
        if ((key, product) in seen or product not in MARKETS or key not in frozen
                or key.split('_')[2:] != [r['away_team'], r['home_team']]):
            raise ValueError('mismatch or duplicate ' + key)
        seen.add((key, product))
        h, a = int(r['home_score']), int(r['away_score'])
        if (h-a, h+a) != finals[key]:
            raise ValueError('conflicting final ' + key)
        line = 0. if product == 'moneyline' else float(r['raw_line'])
        idx = int(product == 'total')
        diff = finals[key][idx] - line
        g = frozen[key]
        team = settle(g['independent'][idx], err['independent', idx], line)
        # QB ML is conditional. Use the historical QB residual tie rate only
        # for the pool's mass calculation, never as an official refund estimate.
        ref = settle(g['reference'][idx], err['reference', idx], line)
        if product == 'moneyline':
            ref = ((1-ref[1])*g['p'], ref[1], (1-ref[1])*(1-g['p']))
        pool = tuple(.65*x + .35*y for x, y in zip(ref, team))
        row = dict(event=key, week=key[:7], market=product, line=line,
                   y=None if diff == 0 else int(diff > 0))
        for name, mass in [('reference', ref), ('independent', team), ('pool', pool)]:
            row[name] = mass[0]/(mass[0] + mass[2])
            row[name+'_equal'] = mass[1]
        if product == 'moneyline':
            row['switch'] = g['switch']
        side, opp = implied(r['side_odds']), implied(r['opposite_odds'])
        row['benchmark'] = side/(side+opp)
        output.append(row)
    if seen != set(itertools.product(frozen, MARKETS)):
        raise ValueError('incomplete matched set')
    return output


def scores(rows, name):
    p = [r[name] for r in rows]
    y = [r['y'] for r in rows]
    calls = [int((v > .5) == bool(t)) for v,t in zip(p,y) if v != .5]
    b = [(v-t)**2 for v,t in zip(p,y)]
    ll = [-math.log(max(1e-12, v if t else 1-v)) for v,t in zip(p,y)]
    return dict(brier=st.mean(b), log_loss=st.mean(ll), hits=sum(calls), calls=len(calls),
                bias=st.mean(p)-st.mean(y), sharpness=st.pstdev(p))


def interval(rows, name, base):
    weeks = defaultdict(list)
    for r in rows:
        weeks[r['week']].append((r[name]-r['y'])**2 - (r[base]-r['y'])**2)
    blocks = [(sum(v),len(v)) for _, v in sorted(weeks.items())]
    rng = random.Random(20261222)
    samples = []
    for _ in range(2000):
        vals, sizes = zip(*rng.choices(blocks,k=len(blocks)))
        samples.append(sum(vals)/sum(sizes))
    samples.sort()
    return [samples[49],samples[1949]]


def summarize(rows):
    report = {}
    for market in MARKETS:
        group = [r for r in rows if r['market']==market]
        ds = [r for r in group if r['y'] is not None]
        names = ['reference','independent','pool','benchmark']
        if market == 'moneyline':
            names.append('switch')
        out = dict(decisions=len(ds), equalities=len(group)-len(ds),
                   metrics={}, disagreements={}, by_season={})
        for name in names:
            stats = scores(ds, name)
            for base in ('reference','benchmark'):
                if name != base:
                    stats['brier_delta_95_vs_'+base] = interval(ds,name,base)
            out['metrics'][name] = stats
            out['by_season'][name] = {s: scores([r for r in ds if r['week'][:4]==s],name)
                                      for s in sorted({r['week'][:4] for r in ds})}
        for a,b in itertools.combinations(names,2):
            comparable = [r for r in group if r[a]!=.5 and r[b]!=.5]
            n = len(comparable)
            diff = sum((r[a]>.5)!=(r[b]>.5) for r in comparable)
            out['disagreements'][a+' vs '+b] = dict(n=n, different=diff,
                    review=(diff/n < .1) if n else None)
        report[market] = out
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,default=Path.cwd())
    parser.add_argument('--archive',type=Path,default=Path('audit'))
    parser.add_argument('--out',required=True,type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    def save(name, value):
        (args.out/name).write_text(json.dumps(value, indent=2, sort_keys=True,allow_nan=False)+'\n')
    inputs, receipt = acquire(args.repo, args.archive)
    save('input-receipt.json',receipt)
    if not receipt['complete']:
        raise SystemExit('missing verified input, see input-receipt.json')
    rows = replay(inputs['qb'],inputs['market'])
    save('rows.json',rows)
    here = Path(__file__).parent
    results = summarize(rows)
    save('results.json',dict(status='UNTIMED_DIAGNOSTIC',promotion=False,units=0,
                             overlay=False,action=False,results=results,
                             hashes={p.name:digest(p.read_bytes()) for p in (
                                 here/'blind.py',here/'planner.py',here/'replay.py',
                                 here/'PROTOCOL.md',args.out/'rows.json')}))
    for k,v in results.items():
        print(k,v['decisions'],v['equalities'])
        for n,m in v['metrics'].items():
            print(n, *(round(m[q],6) for q in ('brier','log_loss','hits','calls')),
                  m.get('brier_delta_95_vs_reference'))
        print(v['disagreements'])

if __name__ == '__main__':
    main()
