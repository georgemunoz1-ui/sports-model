"""Postgame research only. Never writes to model state, odds or a registry.

Usage: python scripts/slate_reliability.py --games Games.csv --settlements
Settlements.csv --latest /path/to/archive --first /path/to/first --out newdir
Each archive has board.json and evidence/draws/<id with colon as hyphen>.npz.
Only the aggregate JSON is suitable for embedding in the public visual.
"""
import argparse
import csv
from datetime import datetime
import hashlib
import io
import json
import math
from pathlib import Path

MARKETS = ('ML', 'ATS', 'OU')
BANDS = (('50–60', .5, .6), ('60–70', .6, .7), ('70+', .7, 2), ('60+', .6, 2))
CLOCK = dict(ML='ml_clock', ATS='spread_clock', OU='total_clock')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def stamp(value):
    when = datetime.fromisoformat(value.replace('Z', '+00:00'))
    check(when.utcoffset() is not None, 'missing timezone')
    return when


def implied(odds):
    x = float(odds)
    check(math.isfinite(x) and abs(x) >= 100, 'invalid American price')
    return 100 / (100 + x) if x > 0 else -x / (100 - x)


def unique(rows):
    index = {}
    for row in rows:
        key = row['league'], row['id']
        check(all(key) and key not in index, 'duplicate or missing event')
        index[key] = row
    return index


def decisions(games, settlements):
    """One priced decisive pre-start preferred side per event and market."""
    schedule = unique(games)
    scores, seen = [], set()
    for s in settlements:
        k = s['market']
        check(k in MARKETS, 'unrecognized market')
        if str(s['early']) != 'True' or s['result'] not in ('W', 'L'):
            continue
        if not all(s.get(x) for x in ('price', 'opposite_price', 'book', 'captured')):
            continue
        event = s['league'], s['id']
        g = schedule[event]
        if max(stamp(g[CLOCK[k]]), stamp(s['captured'])) >= stamp(g['scheduled']):
            continue
        check((event, k) not in seen, 'duplicate or mirror observation')
        seen.add((event, k))
        check(s['result'] == g[k] and s['call'] == g[k+'_call'], 'grade or side differs')
        check(g['final'].lower().startswith('final'), 'unsettled event')
        home, away = int(g['home_points']), int(g['away_points'])
        line = float(s['line'])
        if k == 'OU':
            check(s['side'] in ('Over', 'Under'), 'invalid total side')
            margin = (home+away-line) * (1 if s['side']=='Over' else -1)
        else:
            check(s['side'] in ('home', 'away') and (k!='ML' or line==0), 'invalid team side')
            margin = (home-away) * (1 if s['side']=='home' else -1) + line
        y = int(s['result']=='W')
        check(margin != 0 and math.isfinite(margin) and y == int(margin>0), 'wrong settlement')
        p = float(s['conditional_p'])
        check(.5 <= p <= 1 and abs(p-float(g[k+'_prob'])) < 1e-10, 'invalid preferred probability')
        a, b = implied(s['price']), implied(s['opposite_price'])
        q = a/(a+b)
        loss, base = (p-y)**2, (q-y)**2
        for field, value in [('fair', q), ('brier', loss), ('market_brier', base)]:
            check(abs(float(s[field])-value)<1e-10, 'mismatch '+field)
        scores.append(dict(id=s['id'], league=s['league'], market=k,
                           game=g['away']+' @ '+g['home'], method=g['method'],
                           start=g['scheduled'], forecast=g[CLOCK[k]], quote=s['captured'],
                           book=s['book'], price=s['price'], opposite_price=s['opposite_price'],
                           side=s['side'], line=line, actual_total=home+away,
                           p=p, high=p>=.60, fair=q, win=y, brier=loss, market_brier=base,
                           excess=loss-base, draw_hash=g['draw_hash']))
    return scores


def reliability(scores):
    """League and pooled diagnostics. 60+ overlaps both upper bins."""
    scores = list(scores)
    result = {}
    for league in ['All'] + sorted({s['league'] for s in scores}):
        result[league] = {}
        for market in MARKETS:
            stack = []
            for name, lo, hi in BANDS:
                rows = [s for s in scores if (league=='All' or s['league']==league)
                        and s['market']==market and lo<=s['p']<hi]
                n = len(rows)
                wins = sum(s['win'] for s in rows)
                stack.append(dict(band=name, n=n, wins=wins,
                                  mean_p=math.fsum(s['p'] for s in rows)/n if n else None,
                                  rate=wins/n if n else None))
            result[league][market] = stack
    return result


def attribution(first, last, first_line, last_line, actual):
    """Paired total draws. 2x2 decomposition, with no forced grades on pushes."""
    if actual in (first_line, last_line):
        return None
    def loss(values, line):
        w = int((values>line).sum())
        n = w + int((values<line).sum())
        check(n > 0, 'no decisive draws')
        return (w/n-int(actual>line))**2
    aa, ba = loss(first, first_line), loss(last, first_line)
    ab, bb = loss(first, last_line), loss(last, last_line)
    return dict(first=aa, fixed=ba, original_at_last=ab, last=bb,
                forecast_first=ba-aa, line_second=bb-ba,
                line_first=ab-aa, forecast_second=bb-ab)


def draws(root, row):
    import numpy as np
    name = row['id'].replace(':', '-')
    check(Path(name).name == name, 'invalid game id')
    data = (root/'evidence'/'draws'/(name+'.npz')).read_bytes()
    check(hashlib.sha256(data).hexdigest()==row['sha256'], 'unbound draws')
    with np.load(io.BytesIO(data), allow_pickle=False) as z:
        t = z['total'] if 'total' in z else z['home'].astype('int64') + z['away']
    check(t.ndim == 1 and len(t)==row['total_draws'] and np.isfinite(t).all(), 'draw count')
    return t


def audit_totals(scores, latest, first=None):
    now = unique(json.loads((latest/'board.json').read_bytes()))
    prior = unique(json.loads((first/'board.json').read_bytes())) if first else {}
    rows = []
    for s in scores:
        if s['market']!='OU':
            continue
        key = s['league'], s['id']
        r = now[key]
        check(r['sha256']==s['draw_hash'] and r['total_line']==s['line']
              and r['away']+' @ '+r['home']==s['game'] and r['OU_side']==s['side']
              and r['book']==s['book'] and r['capture']==s['quote']
              and r['over_price']==float(s['price' if s['side']=='Over' else 'opposite_price'])
              and r['under_price']==float(s['price' if s['side']=='Under' else 'opposite_price']),
              'snapshot mismatch')
        t = draws(latest, r)
        diff = (t.astype(float)-s['line'])*(1 if s['side']=='Over' else -1)
        n = int((diff!=0).sum())
        check(n>0 and abs(int((diff>0).sum())/n-s['p'])<1e-10, 'draw probability mismatch')
        row = dict(s, trials=len(t), decisive_trials=n, matched_refresh=False)
        a = prior.get(key)
        if a and a.get('total_line') is not None:
            start = stamp(r['start_PT'])
            check(all(a[k]==r[k] for k in ('home','away','start_PT')), 'snapshot identity')
            if (stamp(a['as_of']) < stamp(r['as_of']) < start
                    and max(stamp(a['capture']), stamp(a.get('total_clock') or a['distribution_clock'])) < start):
                v = attribution(draws(first,a), t, a['total_line'], s['line'], s['actual_total'])
                if v:
                    row.update(v, matched_refresh=True, first_line=a['total_line'],
                               first_hash=a['sha256'])
        rows.append(row)
    return rows


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('games','settlements','latest','first','out'):
        parser.add_argument('--'+name, required=name!='first', type=Path)
    args = parser.parse_args()
    scores = decisions(read(args.games), read(args.settlements))
    verified = audit_totals(scores, args.latest, args.first)
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out/'reliability.json').write_text(json.dumps(reliability(scores), allow_nan=False, indent=2)+'\n')
    with (args.out/'verification.csv').open('x', newline='') as f:
        writer = csv.DictWriter(f,list(dict.fromkeys(k for row in verified for k in row)))
        writer.writeheader()
        writer.writerows(verified)


if __name__=='__main__':
    main()
