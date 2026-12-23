"""Import original hosted CBB and NFL research evidence, without fitting or promotion."""
import hashlib
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np


def check(value, label):
    if not value:
        raise ValueError(label)


def clock(value):
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    check(t.tzinfo is not None, 'missing UTC offset')
    return t


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def stage(base, day, league):
    rid = os.getenv('GITHUB_RUN_ID', '*')
    attempt = os.getenv('GITHUB_RUN_ATTEMPT', '*')
    folders = list(base.glob(f'evidence-{league}-{day}-{rid}-{attempt}'))
    check(len(folders) == 1, f'{len(folders)} matching stages')
    folder = folders[0].resolve()
    manifest = (folder / 'stage_manifest.json').read_bytes()
    hashes = json.loads(manifest)

    def read(name, expected=None):
        p = (folder / name).resolve()
        check(p.is_relative_to(folder), 'invalid artifact path')
        raw = p.read_bytes()
        check(sha(raw) == hashes[name] and (expected is None or sha(raw) == expected),
              'digest mismatch ' + name)
        return raw

    r = json.loads(read('stage_receipt.json'))
    check(r['schema'] == 'sports.daily_card_stage.v1' and r['stage'] == league and r['date'] == day
          and folder.name == f"evidence-{league}-{day}-{r['run_id']}-{r['run_attempt']}"
          and os.getenv('GITHUB_SHA', r['code_sha']) == r['code_sha'], 'wrong stage identity')
    check(r['status'] in ('VERIFIED_NATIVE_OUTPUT', 'PARTIAL_NATIVE_OUTPUT') and r['research_only'] is True
          and r['official_units'] == 0 and r['action_authority'] is False and r['market_overlay'] is False,
          'stage not authorized for research import')
    c = json.loads(read(r['card'], r['card_sha256']))
    created = clock(c['generated_at_utc'])
    check(c['league'] == league.upper() and c.get('market_input', False) is False
          and clock(c['as_of_utc']) <= created and clock(r['started_at_utc']) <= created
          <= clock(r['finished_at_utc']) <= datetime.now(timezone.utc), 'invalid stage clock or league')
    provenance = dict(stage=folder.name, manifest_sha256=sha(manifest), code_sha=r['code_sha'],
                      receipt_sha256=hashes['stage_receipt.json'], card_sha256=r['card_sha256'])
    return r, c, read, provenance


def team(name):
    return {'LAR':'LA', 'WSH':'WAS'}.get(name, name)


def forecast(g, r, c):
    key = str(g['id'])
    check(key.isdigit(), 'invalid ESPN id')
    start = clock(g['start'])
    check(clock(c['generated_at_utc']) < start, 'late forecast')
    candidates = [f for f in c['forecasts'] if f.get('event_id') in r['verified_event_ids']
                  and (f['event_id'] == 'CBB:' + key if g['league'] == 'CBB' else
                       (team(f['home_team']), team(f['away_team'])) == (team(g['habbr']), team(g['aabbr'])))]
    check(len(candidates) == 1, f'{len(candidates)} verified matches')
    f = candidates[0]
    check(f['forecast_status'] == 'FORECAST_GENERATED' and f['action_authority'] is False
          and clock(f['start_time_utc']) == start, 'clock/status mismatch')
    return f


def cbb(g, f, read):
    x = f['model_input_snapshot']
    check((x['h'], x['a'], x['id'], x['neutral']) == (g['hid'], g['aid'], g['id'], g['neutral'])
          and clock(x['utc']) == clock(g['start']) and f['settlement'] == 'FULL_GAME_INCLUDING_OVERTIME',
          'CBB identity mismatch')
    s = f['simulation']
    raw = read('native/' + s['file'], s['sha256'])
    with np.load(io.BytesIO(raw), allow_pickle=False) as source:
        h, a = source['home'], source['away']
    check(h.shape == a.shape == (s['n'],) and h.dtype.kind in 'iu' and a.dtype.kind in 'iu'
          and np.all(h != a) and np.mean(h > a) == f['p_home_win_sim']
          and sha(np.column_stack((h, a)).tobytes()) == s['packed_pair_sha256'], 'CBB scores')
    return h, a, s


def binary(f, read, root, key, created):
    s = f['simulation']['binary']
    raw = read('card/draws/' + f['event_id'] + '/winner_draws.npy')
    w = np.load(io.BytesIO(raw), allow_pickle=False)
    check(w.shape == (s['count'],) and w.dtype.kind in 'iub' and np.all((w == 0) | (w == 1))
          and sha(w.tobytes()) == s['sha256'] and w.mean() == s['home_win_probability']
          and s['scope'].startswith('BINARY_NON_TIE') and '.qb.' in f['model_id'], 'QB winner')
    path = f'native-scores/{key}-winner.npy'
    with (root / path).open("xb") as target:
        target.write(raw)
    return dict(ml_home=float(w.mean()), ml_created=created, ml_model=f['model_id'],
                ml_draws=path, ml_sha256=sha(raw), ml_count=len(w), ml_seed=s['seed'])


def combined(g, f, read, receipt, created):
    prefix = 'designation-research/' + f['event_id'] + '/'
    d = json.loads(read(prefix + 'result.json'))
    t = d['trace']
    e = t['event']
    check(d['event_id'] == e['event_id'] == f['event_id'] and e['home_team'] == f['home_team']
          and e['away_team'] == f['away_team'] and clock(e['start_time_utc']) == clock(g['start'])
          and e['gameday'] == receipt['date'] and bool(t['features']['neutral_site']) == g['neutral'],
          'NFL combined identity mismatch')
    check(clock(t['cutoff_utc']) <= clock(d['computed']) < clock(g['start'])
          and clock(created) <= clock(d['computed']) <= clock(receipt['finished_at_utc']),
          'NFL combined clock')
    check(t['selected_arm'] == 'combined' and t['market_input'] is False and d['action_authority'] is False
          and t['action_authority'] is False and d['settlement_eligible'] is False, 'NFL arm')
    s = t['score_simulation']
    p = np.load(io.BytesIO(read(prefix + 'pairs.npy', d['pairs_sha256'])), allow_pickle=False)
    check(s['target'] == 'FINAL_SCORE_INCLUDING_OVERTIME' and p.shape == (s['n'], 2)
          and p.dtype.kind in 'iu' and sha(p.tobytes()) == s['sha256']
          and np.allclose(p.mean(axis=0), [s['mean_home_score'], s['mean_away_score']], rtol=0, atol=1e-8)
          and np.isclose(p.sum(axis=1).mean(), d['mean_total'], rtol=0, atol=1e-8), 'NFL joint scores')
    return p[:, 0], p[:, 1], s, d


def native(games, root: Path, stages: Path):
    out, winners, log, cache = {}, {}, {}, {}
    (root / 'native-scores').mkdir(parents=True, exist_ok=True)
    for g in games:
        if g['league'] not in ('CBB', 'NFL'):
            continue
        key = g['id']
        record = log[key] = {}
        try:
            day = clock(g['start']).astimezone(ZoneInfo('America/Los_Angeles')).date().isoformat()
            group = day, g['league'].lower()
            if group not in cache:
                cache[group] = stage(stages, *group)
            r, c, read, provenance = cache[group]
            record.update(provenance)
            f = forecast(g, r, c)
            record['source_event_id'] = f['event_id']
            created = c['generated_at_utc']
            row = dict(model=f['model_id'], cutoff=c['as_of_utc'], created=created, draws=f'native-scores/{key}.npz')
            if g['league'] == 'CBB':
                h, a, s = cbb(g, f, read)
                row['notes'] = 'Hosted CBB research pairs including OT. Confidence uncalibrated.'
            else:
                try:
                    winners[key] = binary(f, read, root, key, created)
                    row.update(winners[key])
                except Exception as exc:
                    record['winner_error'] = str(exc)
                if key in winners:
                    diag = f.get('diagnostics', {})
                    if diag.get('event', {}).get('event_id') == f['event_id']:
                        winners[key]['report_missing_count'] = diag.get('features', {}).get('report_missing_count')
                        part = diag.get('arms', {}).get('combined', {}).get('contribution_trace', {}).get('total_points', {})
                        winners[key]['report_contribution'] = part.get('features', {}).get('report_missing_count')
                    try:
                        control = json.loads(read('designation-research/inputs.json'))
                    except (OSError, KeyError, ValueError):
                        control = {}
                    hold = control.get('holds', {}).get(f['event_id'])
                    if hold:
                        winners[key]['native_total_hold'] = str(hold)
                        raise ValueError(str(hold))
                h, a, s, d = combined(g, f, read, r, created)
                trace = d['trace']
                row.update(model=trace['model_id'], cutoff=trace['cutoff_utc'], created=d['computed'],
                           report_missing_count=trace['features']['report_missing_count'])
                row['notes'] = ('QB ML conditional on no tie, ties refund. ' if key in winners else
                                'Combined ML only, QB draw verification failed. ') + (
                    'Combined research scores include OT. Key margins uncalibrated. Verify weather and inactives.')
            check(len(h) > 0 and h.min() >= 0 and a.min() >= 0, 'invalid scores')
            path = root / row['draws']
            with path.open("xb") as target:
                np.savez_compressed(target, home=h, away=a)
            row.update(seed=s["seed"], sha256=sha(path.read_bytes()), n=len(h), prior_to_start=True)
            record.update(seed=s['seed'], n=len(h), source_sha256=s['sha256'],
                          output_sha256=sha(path.read_bytes()), model=row['model'], created=row['created'])
            out[key] = row
        except Exception as exc:
            record['error'] = str(exc)
    for name, payload in [('native-log', log), ('native-ml', winners)]:
        with (root / (name + '.json')).open('x') as target:
            json.dump(payload, target, sort_keys=True, indent=2)
    return out
