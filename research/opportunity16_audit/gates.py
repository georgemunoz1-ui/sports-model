"""Read-only verification for the pinned December 16 archives. No producer dependencies in this module."""
import json, hashlib, zipfile
from pathlib import Path
from statistics import NormalDist
import pandas as pd
import numpy as np
MARKETS = ['PTS', 'REB', 'AST', '3PM', 'PRA', 'PR', 'PA', 'RA']
KEY = ['event', 'player_id', 'market']


def check(ok, message):
    if not ok:
        raise ValueError(message)


def equal(x, y, label):
    check(np.allclose(x, y, atol=1e-11, rtol=0, equal_nan=False), label)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def canonical(obj):
    return sha(json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode())


def unique(frame, keys):
    check(not frame[keys].isna().any().any() and (not frame.duplicated(keys).any()), f'bad or duplicate key {keys}')


def jsonfile(p):
    return json.loads(p.read_bytes())


def csvfile(p):
    return pd.read_csv(p, keep_default_na=False, na_values=[''], float_precision='round_trip')


def write(path, rows):
    pd.DataFrame(rows).to_csv(path, index=False)


def arrays(p):
    with np.load(p, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def sample_stats(x, r, base=False):
    check(x.ndim == 1 and x.dtype.kind in 'iu' and (x.size > 0) and (type(r.draws) != bool) and (x.size == r.draws) and (x.min() >= 0) and (x.max() < 10000), 'invalid counts or N')
    check(not isinstance(r.line, (bool, np.bool_)), 'boolean line')
    line = float(r.line)
    check(np.isfinite(line) and line % 1 == 0.5, 'unsupported contract')
    counts = np.bincount(x)
    n = x.size
    mu = float(x.mean())
    sd = float(x.std(ddof=0))
    over = int((x > line).sum())
    under = int((x < line).sum())
    q = np.quantile(x, [0.1, 0.5, 0.9], method='inverted_cdf')
    check(not any((isinstance(i, (bool, np.bool_)) for i in [r.mean if base else r.adjusted, r.over, r.q10, r.q50, r.q90])), 'boolean output')
    equal([mu, over / n, *q], [r.mean if base else r.adjusted, r.over, r.q10, r.q50, r.q90], 'mean, strict over or quantile mismatch')
    if base:
        equal([under / n, 0], [r.under, r.push], 'baseline settlement mismatch')
    check(over + under == n, 'bad mass')
    lo, hi = (int(x.min()), int(x.max()))
    gaps = [v for v in range(lo, hi + 1) if not counts[v]]
    z = NormalDist().inv_cdf(over / n) if 0 < over < n and 2 * over != n else None
    implied = (mu - line) / z if z and z * (mu - line) > 0 else None
    return (dict(n=n, mean=mu, over_n=over, under_n=under, p_over=over / n, sd=sd, normal_equiv=implied, min=lo, max=hi, distinct=int((counts > 0).sum()), q10=int(q[0]), q50=int(q[1]), q90=int(q[2]), max_atom=counts.max() / n, gaps='|'.join(map(str, gaps)), under_mean=x[x < line].mean() if under else None, over_mean=x[x > line].mean() if over else None, review='CONSTANT' if lo == hi else 'INTERIOR_GAPS' if gaps else 'NO_INTERIOR_GAPS'), counts)


def check_joint(y):
    check(y.ndim == 2 and y.shape[1] == 8 and (y.dtype.kind in 'iu') and np.all(y >= 0), 'invalid NBA joint array')
    p, r, a, t, pra, pr, pa, ra = y.astype('int64').T
    check(np.all((p >= 3 * t) & (p + r + a == pra) & (p + r == pr) & (p + a == pa) & (r + a == ra)), 'broken NBA identities')


def inspect_zip(z, m):
    check(z.stat().st_size == m['size_in_bytes'] and 'sha256:' + sha(z.read_bytes()) == m['digest'], 'outer SHA mismatch ' + z.name)
    with zipfile.ZipFile(z) as f:
        check(sum((e.file_size for e in f.infolist())) < 300000000, 'expansion limit')
        names = [p for p in f.namelist() if not p.endswith('/')]
        check(len(names) == len(set(names)), 'duplicate zip entry')
        sums = {}
        for line in f.read('SHA256SUMS').decode().splitlines():
            digest, name = line.split(None, 1)
            name = name.removeprefix('./')
            check(name not in sums and '..' not in Path(name).parts and (not Path(name).is_absolute()), 'unsafe name')
            check(sha(f.read(name)) == digest, 'inner SHA mismatch ' + name)
            sums[name] = digest
        check(set(names) == set(sums) | {'SHA256SUMS'}, 'unmanifested entries')
        if m['name'].startswith('player-'):
            r = json.loads(f.read('receipt.json'))
            check(int(r['run']) == m['run'] and r['scope'] == m['name'][7:] and (r['code'] == m['sha']) and (r['registration'] is False) and (r['prices'] is False) and (r['status'] == 'RED_HOLD') and (r['units'] == 0) and (r['action'] is False), 'receipt')
    return len(sums)


def live_gate(r):
    """Arithmetic failures raise before this point. Shape is a separate quality gate."""
    if r['disposition'] != 'CONDITIONAL':
        return 'WITHHOLD_' + r['disposition']
    if r['distinct'] < 2 or min(r['over_n'], r['under_n']) == 0:
        return 'HOLD_DEGENERATE_OR_ONE_SIDED'
    if r['gaps']:
        return 'HOLD_REVIEW_GAPS'
    return 'HOLD_RESEARCH'


def validate_support(stage, out):
    """Require every frozen scenario and every array before releasing diagnostics."""
    support = []
    baseline = []
    hist = {}
    goalies = []
    dispositions = []
    for sport in ['nba', 'nhl']:
        root = stage / ('player-' + sport)
        ctr = csvfile(root / 'rows.csv')
        adj = csvfile(root / 'adjusted.csv')
        for t in [ctr, adj]:
            unique(t, KEY)
        keys = KEY + ['team', 'player', 'line']
        check(len(ctr) == len(adj) == len(ctr.merge(adj, on=keys, validate='1:1')), 'missing or extra scenario')
        ctr = ctr.set_index(KEY, drop=False)
        folder = root / ('rotation_samples' if sport == 'nba' else 'ice_samples')
        expected = set()
        for (event, pid), group in adj.groupby(['event', 'player_id']):
            fn = f"{event.split(':')[1]}_{pid}.npz"
            original = arrays(root / 'samples' / fn)['counts']
            path = folder / fn
            if sport == 'nba':
                check(set(group.market) == set(MARKETS), 'missing NBA channel')
                check_joint(original)
                suppressed = group.availability.eq('Out').all()
                check(group.availability.nunique() == 1 and (group.reason.str.contains('suppressed') == suppressed).all(), 'suppression reason')
                check((pd.to_datetime(group.generated_utc, utc=True) < pd.to_datetime(group.tip_utc, utc=True)).all(), 'late row')
                if suppressed:
                    check((group.draws == 0).all() and group[['adjusted', 'over', 'q10', 'q50', 'q90']].isna().all().all() and (not path.exists()), 'suppression leak')
                else:
                    t = arrays(path)
                    counts = t['counts']
                    check_joint(counts)
                    budget = arrays(folder / f"{event.split(':')[1]}_{ctr.loc[event, pid, 'PTS'].team_id}_budget.npz")
                    idx = np.flatnonzero(budget['ids'] == str(pid))
                    check(len(idx) == 1, 'budget player')
                    mins = budget['regulation'][idx[0]]
                    check(np.all((budget['regulation'] >= 0) & (budget['regulation'] <= 48)) and np.all(budget['reserve'] >= 0), 'invalid minutes')
                    equal(budget['regulation'].sum(axis=0) + budget['reserve'], 240, 'minute total')
                    check(np.array_equal(t['index'], np.flatnonzero(mins > 0)) and len(t['index']) == len(counts), 'conditional support mismatch')
                    equal(group.adjusted_reg_min, mins[mins > 0].mean(), 'conditional minutes')
            else:
                check(len(group) == 1, 'NHL market count')
                suppressed = False
                check(sha(path.read_bytes()) == group.sample_sha256.iloc[0], 'NHL sample hash')
                counts = arrays(path)['counts']
            if not suppressed:
                expected.add(fn)
            for r in group.itertuples(index=False):
                x = ctr.loc[event, pid, r.market]
                b = next(pd.DataFrame([x]).itertuples(index=False))
                j = MARKETS.index(r.market) if sport == 'nba' else None
                u = original[:, j] if j is not None else original
                bstats, bh = sample_stats(u, b, True)
                equal([r.baseline, r.baseline_over], [bstats['mean'], bstats['p_over']], 'baseline link')
                cf = 'counterfactual' in r.reason
                status = r.availability if sport == 'nba' else r.status
                if sport == 'nhl':
                    check(cf == (status in ('OUT', 'BACKUP', 'CONFLICT')), 'counterfactual leak')
                    check(pd.Timestamp(r.start_utc) == pd.Timestamp(b.start_utc), 'NHL target time')
                else:
                    check(pd.Timestamp(r.tip_utc) == pd.Timestamp(b.tip_utc), 'NBA target time')
                disposition = 'SUPPRESSED' if suppressed else 'COUNTERFACTUAL' if cf else 'CONDITIONAL'
                meta = dict(event=event, team=r.team, player_id=pid, player=r.player, market=r.market, line=r.line, availability=status, disposition=disposition)
                dispositions.append({**meta, 'reason': r.reason})
                row_key = f'{event}/{pid}/{r.market}'
                check('baseline/' + row_key not in hist, 'duplicate histogram')
                baseline.append(dict(**meta, **bstats, arm='baseline', sample_sha256=sha((root / 'samples' / fn).read_bytes()), column=j))
                hist['baseline/' + row_key] = bh.tolist()
                if suppressed:
                    continue
                a = counts[:, j] if j is not None else counts
                stats, h = sample_stats(a, r)
                rec = {**meta, **stats, 'arm': 'adjusted', 'sample_sha256': sha(path.read_bytes()), 'column': j}
                support.append(rec)
                hist['adjusted/' + row_key] = h.tolist()
                if r.market == 'goalie_saves' and r.status == 'PROJECTED':
                    goalies.append(rec)
        check({p.name for p in folder.glob('*.npz') if not p.name.endswith('_budget.npz')} == expected, 'array census mismatch')
    check(len(goalies) == 8 and len(set((r['team'] for r in goalies))) == 8, 'projected goalie coverage')
    check(len(baseline) == 2226 and len(support) == 2186 and (len(hist) == 4412), 'live population')
    for r in baseline + support:
        r['integrity'] = 'PASS'
        r['gate'] = live_gate(r)
        r['push_n'] = 0
        r['action'] = False
    write(out / 'live_support.csv', baseline + support)
    write(out / 'goalies.csv', goalies)
    (out / 'histograms.json').write_text(json.dumps(hist, ensure_ascii=False, sort_keys=True))
    write(out / 'dispositions.csv', dispositions)
    return (pd.DataFrame(dispositions), pd.DataFrame(support))


def nba_checks(stage, out, disp):
    d = stage / 'player-nba'
    r = csvfile(d / 'rotation_players.csv').query('live')
    b = csvfile(d / 'rotation_budget.csv').query('live')
    rows = csvfile(d / 'rows.csv')
    idmap = rows[['event', 'team', 'team_id']].drop_duplicates()
    ex = csvfile(d / 'exclusions.csv')
    ex['event'] = 'NBA:' + ex.event.astype(str)
    ex = ex.merge(idmap)
    keys = ['event', 'team', 'player_id']
    unique(ex, keys)
    unique(r, keys)
    p = rows[keys].drop_duplicates()
    check(len(r) == len(p) + len(ex) and len(r.merge(p, on=keys)) == len(p) and (len(r.merge(ex, on=keys)) == len(ex)) and (not len(p.merge(ex, on=keys))), 'rotation census')
    d2 = disp[disp.event.str.startswith('NBA:')].copy()
    c = []
    for row in b.itertuples():
        f = d2[d2.team == row.team]
        check(f.reason.str.startswith(row.source).all(), 'warning not propagated')
        c.append(dict(team=row.team, event=row.event, source=row.source, unmatched=row.unmatched, rotation_players=len(r[r.team == row.team]), excluded=len(ex[ex.team == row.team]), modeled_players=f.player_id.nunique(), scenarios=len(f), conditional=(f.disposition == 'CONDITIONAL').sum(), suppressed=(f.disposition == 'SUPPRESSED').sum()))
    write(out / 'nba_teams.csv', c)
    i = csvfile(d / 'injuries.csv')
    u = b[['team', 'unmatched']].dropna().copy()
    u['player'] = u.unmatched.str.split('|')
    unmatched = u.explode('player')[['team', 'player']].merge(i, how='left', validate='1:1')
    check(not unmatched.status.isna().any(), 'missing report match')
    write(out / 'nba_unmatched.csv', unmatched)
    check(len(c) == 26 and len(unmatched) == 39, 'report census')


def paired_keys(ctrl, adj, match):
    unique(ctrl, KEY)
    unique(adj, KEY)
    check(len(ctrl.merge(adj, on=KEY + match, validate='1:1')) == len(adj) == len(ctrl), 'pair mismatch')
    z = ctrl.set_index(KEY).loc[pd.MultiIndex.from_frame(adj[KEY])]
    equal(z.over.values, adj.baseline_over.values, 'probability changed')
    equal(z.brier.values, adj.baseline_brier.values, 'score changed')


def validate_losses(frame):
    y = (frame.actual > frame.line).astype(int)
    check(np.isfinite(frame[['actual', 'line']]).all().all() and (frame.line % 1 == 0.5).all(), 'unsupported outcome')
    for field, pr in [('baseline', 'baseline_over'), ('adjusted', 'over')]:
        check(frame[pr].between(0, 1).all(), 'invalid probability')
        equal((frame[pr] - y) ** 2, frame[field + '_brier'], 'invalid binary score')
        if field + '_mae' in frame:
            equal(abs(frame[field] - frame.actual), frame[field + '_mae'], 'incorrect absolute error')


def load_pairs(stage, out):
    """Validate the full paired population before computing uncertainty."""
    sqlread = pd.read_parquet
    nba, nhl, nfl = [stage / ('player-' + lg) for lg in ['nba', 'nhl', 'nfl']]
    a = csvfile(nba / 'rotation_folds.csv').rename(columns={'observed': 'actual', 'baseline_ae': 'baseline_mae', 'adjusted_ae': 'adjusted_mae'})
    ctrl = csvfile(nba / 'folds.csv').rename(columns={'observed': 'actual'})
    paired_keys(ctrl, a, ['team', 'tip_utc', 'line', 'actual'])
    hist = csvfile(nba / 'history.csv')
    dates = {(t, e): pd.Timestamp(v) for t, e, v in hist[['team_id', 'event', 'tip']].drop_duplicates().itertuples(index=False, name=None)}
    for row in ctrl.drop_duplicates(['event', 'player_id']).itertuples():
        seq = row.history_events.split('|')
        check(len(seq) == row.n_history == len(set(seq)) and all((dates[row.team_id, int(g)] + pd.Timedelta(hours=6) < pd.Timestamp(row.tip_utc) for g in seq)), 'NBA input time')
    check(a.reason.str.startswith('prior participation proxy').all() and a.report_et.isna().all(), 'NBA fold status contamination')
    a['block'] = pd.to_datetime(a.tip_utc, utc=True).dt.tz_convert('America/Los_Angeles').dt.strftime('%Y-%m-%d')
    raw = csvfile(nhl / 'paired_details.csv')
    ctl = csvfile(nhl / 'backtest_details.csv')
    for z in [raw, ctl]:
        unique(z, KEY)
    check(len(ctl.merge(raw, on=KEY + ['team', 'line', 'start_utc', 'actual', 'status'])) == len(raw) == len(ctl), 'NHL unmatched fold')
    b = raw[raw.status == 'scored'].copy()
    paired_keys(ctl[ctl.status == 'scored'], b, ['team', 'line', 'start_utc', 'actual'])
    check(raw.known_out_ids.eq('[]').all(), 'current reports in historical NHL rows')
    for tm, window in jsonfile(nhl / 'nhl_manifest.json')['windows'].items():
        times = [pd.Timestamp(jsonfile(nhl / 'sources' / f'gamecenter_{g}_boxscore.json')['startTimeUTC']) for g in window]
        check(len(window) == 18 and times == sorted(set(times)), 'bad NHL window')
        for rec in raw[raw.team == tm].drop_duplicates('event').itertuples():
            j = window.index(int(rec.event.split(':')[1]))
            check(j >= 12 and times[j] == pd.Timestamp(rec.start_utc) and (max(times[:j]) < times[j]), 'NHL chronology')
    b['block'] = pd.to_datetime(b.start_utc, utc=True).dt.tz_convert('America/Los_Angeles').dt.strftime('%Y-%m-%d')
    c = sqlread(nfl / 'availability_scores.parquet').rename(columns={'game_id': 'event', 'threshold': 'line', 'baseline_p': 'baseline_over', 'adjusted_p': 'over'})
    z = sqlread(nfl / 'scores.parquet').rename(columns={'game_id': 'event', 'stat': 'market', 'threshold': 'line', 'recent_role_p': 'over', 'recent_role_brier': 'brier'})
    receipts = sqlread(nfl / 'draw_receipts.parquet').rename(columns={'game_id': 'event'})
    pairs = c[['event', 'player_id']].drop_duplicates()
    common = z.merge(pairs, on=['event', 'player_id'], validate='m:1')
    paired_keys(common, c, ['line', 'actual', 'date', 'season', 'last_input', 'prior_position'])
    cutoff = c.date.dt.tz_localize('UTC')
    check((c.last_input < c.date).all() and (c.last_out_stamp < cutoff).all() and (c.last_out_stamp >= cutoff - pd.Timedelta(days=7)).all() and (set(c.season) == {2023, 2024}), 'NFL time filter')
    rec = pairs.merge(receipts, on=['event', 'player_id'], validate='1:1').merge(c[['event', 'date']].drop_duplicates(), validate='m:1')
    check(len(rec) == len(pairs) and all((max(i.prior_ids) < i.date.strftime('%Y-%m-%d') for i in rec.itertuples())), 'NFL receipt time')
    exclusions = jsonfile(nfl / 'availability_manifest.json')['player_game_counts']
    for season, g in z.groupby('season'):
        x = exclusions[str(season)]
        check(sum(x.values()) == len(g[['event', 'player_id']].drop_duplicates()) and x.get('included', 0) == len(c[c.season == season][['event', 'player_id']].drop_duplicates()), 'NFL sample census')
    c['block'] = c.event.str[:7]
    seen = []
    per_league = []
    for league, frame, folder in [('NBA', a, nba), ('NHL', b, nhl), ('NFL', c, nfl)]:
        validate_losses(frame)
        t = csvfile(folder / 'paired.csv')
        if league == 'NFL':
            t = t[t.season == 'all']
        check(set(frame.market) == set(t.market) and (not t.market.duplicated().any()), 'summary keys')
        per_league.append(dict(league=league, observations=len(frame), player_games=len(frame[['event', 'player_id']].drop_duplicates()), games=frame.event.nunique(), players=frame.player_id.nunique(), blocks=frame.block.nunique(), first=frame.block.min(), last=frame.block.max()))
        for r in t.itertuples():
            f = frame[frame.market == r.market].copy()
            check(r.n == len(f) and r.games == f.event.nunique(), 'summary denominator')
            diff = f.adjusted_brier - f.baseline_brier
            x = {'delta': float(diff.mean())}
            result = dict(league=league, market=r.market, n=len(f), games=f.event.nunique(), players=f.player_id.nunique(), **x)
            for metric in ['brier', 'mae', 'crps', 'log_loss']:
                if 'baseline_' + metric in f:
                    for arm in ['baseline_', 'adjusted_']:
                        val = f[arm + metric].mean()
                        equal(val, getattr(r, arm + metric), 'summary metric mismatch')
                        result[arm + metric] = val
                    result['delta_' + metric] = result['adjusted_' + metric] - result['baseline_' + metric]
            result['relative_pct'] = -100 * result['delta'] / result['baseline_brier']
            result['promotion'] = 'HOLD'
            seen.append(result)
    write(out / 'original_scores.csv', seen)
    write(out / 'cohorts.csv', per_league)
    check(len(seen) == 15 and (len(a), len(b), len(c)) == (7176, 845, 1768), 'wrong pair population')
    return {'NBA': a, 'NHL': b, 'NFL': c}
