"""Offline, market-informed diagnostics on frozen, externally verified records.

Never imported by market-blind producers. Each call consumes one cohort.
Inputs must already be paired and de-vigged, with source receipts. This
layer checks identities and timing but cannot authenticate a provider.
Price and target probabilities are conditional on decided outcomes.
"""
from datetime import timedelta
from functools import wraps
from math import fsum, isfinite, sqrt
from statistics import NormalDist, mean

from .select_pick import instant, issue_clock, valid, valid_line


def _diagnostic(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        try:
            output = fn(*args, **kwargs)
            output.setdefault('status', 'RESEARCH_ONLY')
        except (ValueError, KeyError, ArithmeticError, TypeError, IndexError) as exc:
            output = dict(status='HOLD', reason=str(exc))
        return dict(output, action=False, official_units=0, release_eligible=False,
                    market_informed=True, diagnostic=fn.__name__)
    return run


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _number(x):
    return type(x) in (int, float) and isfinite(x)


def _identity(r, *fields):
    values = tuple(r[k] for k in fields)
    _check(all(isinstance(v, str) and v and v.strip() == v for v in values), 'Missing identity')
    return values


def _quote(r, cutoff, role='DECISION'):
    _identity(r, 'event_id', 'snapshot_hash')
    group = _identity(r, 'league', 'market_type', 'side', 'settlement_id', 'source', 'devig_method')
    _check(r['quote_role'] == role and valid(r['fair_prob']), 'Quote role or price invalid')
    _check(valid_line(r['market_type'], r['line']), 'Invalid line')
    sides = ('over', 'under') if r['market_type'] == 'TOTAL' else ('away', 'home')
    _check(r['side'] in sides, 'Side mismatch')
    issued, start = issue_clock(r)
    _check(issued <= cutoff, 'Future decision')
    return group, issued, start


@_diagnostic
def fit_ladder(rows, *, as_of):
    """Fit P(X > t) = Phi((mu-t)/sd), using only no-push half lines.

    X is away margin or total. A ladder identifies no cross-market covariance.
    """
    cutoff = instant(as_of)
    pairs = []
    keys = set()
    for r in rows:
        group, issued, start = _quote(r, cutoff)
        keys.add((group, issued, start, r['event_id'], r['snapshot_hash'], instant(r['captured_at'])))
        _check((r['market_type'], r['side']) in (('ATS', 'away'), ('TOTAL', 'over'))
               and r['line'] % 1 == .5, 'Half-line away ATS or over only')
        _check(cutoff < min(start, instant(r['expires_at'])), 'Expired ladder')
        target = -r['line'] if r['market_type'] == 'ATS' else r['line']
        pairs.append((target, NormalDist().inv_cdf(r['fair_prob'])))
    _check(len(keys) == 1 and len(pairs) >= 3, 'Need three simultaneous same-source lines')
    pairs.sort()
    _check(all(a < b and z > y for (a, z), (b, y) in zip(pairs, pairs[1:])),
           'Duplicate or nonmonotone ladder')
    x, z = zip(*pairs)
    mx, mz = mean(x), mean(z)
    slope = fsum((a-mx)*(b-mz) for a, b in pairs) / fsum((a-mx)**2 for a in x)
    sd = -1/slope
    mu = mx + sd*mz
    _check(_number(sd) and sd > 0 and _number(mu), 'Degenerate ladder')
    rmse = sqrt(mean((b-(mu-a)/sd)**2 for a, b in pairs))
    return dict(event_id=r['event_id'], market_type=r['market_type'], source=r['source'],
                snapshot_hash=r['snapshot_hash'], n_lines=len(pairs), mean=mu, sd=sd,
                probit_rmse=rmse, marginal_only=True, joint_available=False)


def _model(row, cutoff):
    key, issued, start = _quote(row, cutoff)
    _check(valid(row['model_prob']) and instant(row['frozen_at']) <= issued,
           'Missing frozen probability')
    return key + _identity(row, 'model_id'), issued, start


def _history(rows, cutoff, cohort=None):
    seen = set()
    events = []
    for r in rows:
        group, issued, start = _model(r, cutoff)
        cohort = cohort or group
        resolved = instant(r['resolved_at'])
        _check(group == cohort and r['event_id'] not in seen, 'Mixed cohort or duplicate event')
        _check(start < resolved <= cutoff and type(r['outcome']) is int and r['outcome'] in (0, 1),
               'Requires resolved binary observations')
        seen.add(r['event_id'])
        events.append((resolved, r['event_id'], r))
    _check(events, 'Empty cohort')
    return [r for _, _, r in sorted(events)]


@_diagnostic
def ridge_residual(history, current, *, as_of, penalty, min_games):
    """Fit y-fair on native-fair with zero intercept. No closing price features."""
    cutoff = instant(as_of)
    group, issued, start = _model(current, cutoff)
    _check(issued == cutoff < start and 'outcome' not in current and 'resolved_at' not in current,
           'Current row must be a frozen ungraded decision at cutoff')
    _check(_number(penalty) and penalty > 0 and type(min_games) is int and min_games >= 2,
           'Invalid prespecified ridge parameters')
    train = _history(history, cutoff, group)
    _check(len(train) >= min_games, 'Insufficient training games')
    _check(all(instant(r['resolved_at']) < issued and r['event_id'] != current['event_id']
               for r in train), 'Training leakage')
    x = [r['model_prob']-r['fair_prob'] for r in train]
    xx = fsum(v*v for v in x)
    _check(xx > 0, 'No model-market variation')
    beta = fsum(v*(r['outcome']-r['fair_prob']) for v, r in zip(x, train))/(xx+penalty)
    correction = beta*(current['model_prob']-current['fair_prob'])
    p = current['fair_prob'] + correction
    _check(valid(p), 'Unbounded ridge prediction')
    return dict(n_train=len(train), beta=beta, penalty=penalty, probability=p,
                residual=correction, last_resolution=train[-1]['resolved_at'],
                event_id=current['event_id'], snapshot_hash=current['snapshot_hash'])


@_diagnostic
def near_select(rows, *, as_of, max_shortfall_pp):
    """Attribution only for archived paper threshold misses, never a fitted selector."""
    _check(_number(max_shortfall_pp) and max_shortfall_pp > 0, 'Invalid attribution band')
    games = _history(rows, instant(as_of))
    misses = []
    for r in games:
        if (r['disposition'], r['reason']) != ('NO_LEAN', 'offered_threshold'):
            continue
        _check(valid(r['blended_prob']) and valid(r['net_offered_prob'])
               and _number(r['min_edge_pp']) and r['min_edge_pp'] >= 0, 'Missing frozen edge inputs')
        shortfall = r['min_edge_pp'] - 100*(r['blended_prob']-r['net_offered_prob'])
        if 0 < shortfall <= max_shortfall_pp + 1e-12:
            misses.append((r['event_id'], shortfall, r['outcome']))
    return dict(n_total=len(games), n_near=len(misses), wins=sum(x[2] for x in misses),
                mean_shortfall_pp=mean(x[1] for x in misses) if misses else None,
                event_ids=[x[0] for x in misses], retrospective_only=True, trained=False)


@_diagnostic
def cusum(rows, *, as_of, k, h, brier_scale, min_games):
    """Sticky two-sided score drift and one-sided excess Brier drift.

    Freeze k, h and Brier scale on earlier data before monitoring.
    """
    _check(all(_number(x) and x > 0 for x in (k, h, brier_scale))
           and type(min_games) is int and min_games >= 2, 'Invalid control settings')
    games = _history(rows, instant(as_of))
    _check(len(games) >= min_games, 'Insufficient monitoring games')
    up = down = excess = 0.
    first = None
    for r in games:
        actual, mu, sd = r['actual'], r['native_mean'], r['native_sd']
        _check(all(_number(x) for x in (actual, mu, sd)) and sd > 0, 'Invalid native moments')
        z = (actual-mu)/sd
        y = r['outcome']
        diff = (r['model_prob']-y)**2-(r['fair_prob']-y)**2
        up, down = max(0., up+z-k), max(0., down-z-k)
        excess = max(0., excess+diff/brier_scale-k)
        _check(all(_number(x) for x in (up, down, excess)), 'Invalid control path')
        if first is None and max(up, down, excess) >= h:
            first = dict(event_id=r['event_id'], up=up, down=down, excess=excess)
    return dict(n_games=len(games), up=up, down=down, excess=excess, first_alarm=first,
                status='HOLD' if first else 'RESEARCH_ONLY')


@_diagnostic
def markouts(entry, quotes, *, as_of, horizons_seconds):
    """Same-book fair-probability markouts in pp. Never interpolate or use a later tick."""
    cutoff = instant(as_of)
    group, issued, start = _quote(entry, cutoff)
    horizons = list(horizons_seconds)
    _check(horizons and all(type(s) is int and s > 0 for s in horizons)
           and len(set(horizons)) == len(horizons), 'Invalid horizons')
    ticks = {}
    for q in quotes:
        other, t, kickoff = _quote(q, cutoff, 'MARKOUT')
        _check((group, start, entry['event_id'], entry['line']) ==
               (other, kickoff, q['event_id'], q['line']), 'Contract mismatch')
        _check(issued < instant(q['captured_at']) and t not in ticks
               and q['snapshot_hash'] != entry['snapshot_hash'], 'Non-independent markout')
        ticks[t] = q
    values = []
    for seconds in sorted(horizons):
        target = issued + timedelta(seconds=seconds)
        _check(target <= cutoff and target < start, 'Unobserved horizon')
        eligible = [t for t in ticks if t <= target]
        _check(eligible, 'Missing markout')
        q = ticks[max(eligible)]
        _check(target < instant(q['expires_at']), 'Stale markout')
        values.append(dict(seconds=seconds, snapshot_hash=q['snapshot_hash'],
                           change_pp=100*(q['fair_prob']-entry['fair_prob'])))
    return dict(event_id=entry['event_id'], marks=values, retrospective_only=True)


@_diagnostic
def grade_close(decision, closing, *, as_of):
    """Retrospective comparison only. A close is never a training input."""
    cutoff = instant(as_of)
    group, issued, start = _model(decision, cutoff)
    source_group, closed, kickoff = _quote(closing, cutoff, 'CLOSE')
    _check(group[:-1] == source_group and kickoff == start
           and closing['line'] == decision['line'] and closing['event_id'] == decision['event_id']
           and closing['snapshot_hash'] != decision['snapshot_hash']
           and issued < instant(closing['captured_at']) <= closed < start < cutoff,
           'Invalid closing benchmark')
    y = decision['outcome']
    _check(type(y) is int and y in (0, 1) and start < instant(decision['resolved_at']) <= cutoff,
           'Unresolved grade')
    return dict(event_id=decision['event_id'], native_brier=(decision['model_prob']-y)**2,
                decision_brier=(decision['fair_prob']-y)**2, close_brier=(closing['fair_prob']-y)**2,
                coin_brier=.25, retrospective_only=True)


@_diagnostic
def lead_lag(samples, *, as_of, horizons_seconds, min_games):
    """A's earlier movement against B's later change, descriptive only.

    Each event supplies leader_before, leader_now, follower_now and follower_ticks.
    Require common decision clocks and exact lines. No causal interpretation.
    """
    cutoff = instant(as_of)
    horizons = list(horizons_seconds)
    _check(type(min_games) is int and min_games >= 3, 'Insufficient requested sample')
    cohort = set()
    seen = set()
    x = []
    changes = {s: [] for s in horizons}
    for sample in samples:
        a, b, c = (sample[key] for key in ('leader_before', 'leader_now', 'follower_now'))
        before, earlier, start = _quote(a, cutoff)
        leader, t, kickoff = _quote(b, cutoff)
        follower, u, other_start = _quote(c, cutoff)
        _check(before == leader and leader[:4] == follower[:4] and leader[5] == follower[5]
               and leader[4] != follower[4] and earlier < instant(b['captured_at']) <= t == u
               and start == kickoff == other_start and a['line'] == b['line'] == c['line']
               and a['event_id'] == b['event_id'] == c['event_id'] and a['event_id'] not in seen
               and a['snapshot_hash'] != b['snapshot_hash'], 'Unmatched lead-lag pair')
        cohort.add((leader, follower, t-earlier))
        seen.add(a['event_id'])
        x.append(100*(b['fair_prob']-a['fair_prob']))
        report = markouts(c, sample['follower_ticks'], as_of=as_of, horizons_seconds=horizons)
        _check(report['status'] == 'RESEARCH_ONLY', 'Missing follower markouts')
        for mark in report['marks']:
            changes[mark['seconds']].append(mark['change_pp'])
    _check(len(cohort) == 1 and len(seen) >= min_games, 'Mixed or sparse lead-lag sample')
    results = []
    for s, y in sorted(changes.items()):
        mx, my = mean(x), mean(y)
        denom = sqrt(fsum((a-mx)**2 for a in x)*fsum((b-my)**2 for b in y))
        _check(denom > 0, 'No movement variation')
        corr = fsum((a-mx)*(b-my) for a, b in zip(x, y))/denom
        results.append(dict(seconds=s, correlation=corr))
    return dict(n_games=len(seen), horizons=results, retrospective_only=True)
