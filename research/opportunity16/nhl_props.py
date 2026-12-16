"""Dec 16 held NHL research. No lineup probabilities, market feed or registration."""
import csv
import hashlib
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np

DAY = '2026-12-16'
PT = ZoneInfo('America/Los_Angeles')
LINES = {'shots_on_goal': 2.5, 'goalie_saves': 24.5}
DRAWS = 20000
SEED = 20261216
GROUPS = ('forwards', 'defensemen', 'goalies')


def clock():
    return datetime.now(UTC)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def start(game):
    return datetime.fromisoformat(game['startTimeUTC'])


def day(game):
    return start(game).astimezone(PT).date().isoformat()


def teams(game):
    return (game['awayTeam']['abbrev'], game['homeTeam']['abbrev'])


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def write_csv(path, rows):
    check(rows, f'No supported records for {path.name}')
    with path.open('x', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def appearances(box, team):
    side = ('awayTeam', 'homeTeam')[teams(box).index(team)]
    result = {}
    for role in GROUPS:
        group = box['playerByGameStats'][side]
        field = 'defense' if role == 'defensemen' and 'defense' in group else role
        for row in group[field]:
            goalie = role == 'goalies'
            if goalie and not row['starter']:
                continue
            if not goalie and not any(map(int, row['toi'].split(':'))):
                continue
            value = row['saves' if goalie else 'sog']
            pid = row['playerId']
            check(pid not in result and isinstance(value, int) and value >= 0,
                  f'Invalid stat in {box["id"]} {pid}')
            result[pid] = (role, value)
    check(sum(role == 'goalies' for role, _ in result.values()) == 1,
          f'Unclear starter {box["id"]} {team}')
    return result


def estimates(history, event, team):
    """Forecast every recently used player before consulting the next box."""
    for pid in sorted(set().union(*history[-5:])):
        role = next(game[pid][0] for game in reversed(history) if pid in game)
        goalie = role == 'goalies'
        values = [game[pid][1] for game in history if pid in game and game[pid][0] == role]
        n = len(values)
        if n < (2 if goalie else 5):
            continue
        pool = [y for game in history for group, y in game.values() if group == role]
        market = 'goalie_saves' if goalie else 'shots_on_goal'
        line = LINES[market]
        key = f'{SEED}/{event}/{team}/{pid}/{market}'
        seed = int(digest(key.encode())[:15], 16)
        rng = np.random.Generator(np.random.PCG64(seed))
        # Empirical predictive distribution with four role-pool pseudo-games.
        draws = np.where(rng.random(DRAWS) < n / (n + 4),
                         rng.choice(values, DRAWS), rng.choice(pool, DRAWS))
        q10, q50, q90 = np.quantile(draws, [.1, .5, .9], method='inverted_cdf')
        over = float(np.mean(draws > line))
        yield dict(event=f'NHL:{event}', team=team, player_id=pid, market=market,
                   n_history=n, mean=float(draws.mean()), q10=int(q10), q50=int(q50),
                   q90=int(q90), line=line, over=over, push=0., under=1-over,
                   seed=seed, draws=DRAWS, role=role), draws, np.asarray(pool)


def score(samples, actual, line):
    # Discrete CRPS, including the gap if the realization exceeds the sample max.
    counts = np.bincount(samples, minlength=actual + 1)
    cdf = counts.cumsum() / len(samples)
    crps = float(np.sum((cdf - (np.arange(len(cdf)) >= actual)) ** 2))
    p = float(np.mean(samples > line))
    err = float(samples.mean()) - actual
    return dict(brier=(p - int(actual > line))**2, crps=crps, mae=abs(err),
                mse=err**2)


def run(out: Path):
    check(os.environ.get('GITHUB_ACTIONS') == 'true', 'Hosted research only')
    opened = clock()
    check('2026-12-15' <= opened.astimezone(PT).date().isoformat() <= DAY, 'Wrong Pacific day')
    out.mkdir(parents=True, exist_ok=True)
    raw = out / 'sources'
    raw.mkdir()
    (out/'samples').mkdir()

    def get(path):
        url = 'https://api-web.nhle.com/v1/' + path
        for attempt in range(4):
            try:
                with urlopen(Request(url, headers={'User-Agent': 'HockeyResearch/1.0'}),
                             timeout=15) as response:
                    payload = response.read()
                    receipt = dict(url=url, retrieved_utc=clock().isoformat(),
                                   server_date=response.headers.get('Date'),
                                   last_modified=response.headers.get('Last-Modified'),
                                   sha256=digest(payload))
                name = path.replace('/', '_')
                (raw / (name + '.json')).write_bytes(payload)
                (raw / (name + '.receipt.json')).write_text(json.dumps(receipt))
                return json.loads(payload)
            except (URLError, TimeoutError, json.JSONDecodeError) as exc:
                if attempt == 3 or (isinstance(exc, HTTPError) and
                                    exc.code < 500 and exc.code != 429):
                    raise
                time.sleep(2 ** attempt)

    slate = [g for d in get('schedule/' + DAY)['gameWeek'] for g in d['games']
             if day(g) == DAY]
    targets = {team: g for g in slate for team in teams(g)}
    check(len(slate) == 4 and len(targets) == 8 and len({g['id'] for g in slate}) == 4
          and all(g['gameType'] == 2 and g['gameScheduleState'] == 'OK' and
                  g['gameState'] in ('FUT', 'PRE') for g in slate), 'Unexpected NHL slate')
    lock = min(map(start, slate))
    check(opened < lock, 'Slate started')
    windows, unique = {}, {}
    with ThreadPoolExecutor(max_workers=4) as worker:
        schedules = worker.map(get, [f'club-schedule-season/{t}/20262027' for t in targets])
        for team, schedule in zip(targets, schedules):
            games = schedule['games']
            target = targets[team]
            check(any(g['id'] == target['id'] and teams(g) == teams(target)
                      and start(g) == start(target) for g in games), 'Schedule conflict')
            prior = sorted((g for g in games if g['gameType'] == 2 and day(g) < DAY
                            and g['gameState'] in ('OFF', 'FINAL') and team in teams(g)),
                           key=start)[-18:]
            check(len({day(g) for g in prior}) == 18, f'Incomplete history {team}')
            windows[team] = prior
            unique.update({g['id']: g for g in prior})
        boxes = dict(zip(unique, worker.map(get, [f'gamecenter/{i}/boxscore' for i in unique])))
        rosters = dict(zip(targets, worker.map(get, [f'roster/{t}/current' for t in targets])))
    cutoff = clock()
    check(cutoff < lock, 'Acquisition after start')
    rows, trials, excluded = [], [], []
    seen = set()
    for team, target in targets.items():
        roster = {}
        for group in GROUPS:
            for person in rosters[team][group]:
                pid = person['id']
                check(pid not in seen, f'Duplicate roster ID {pid}')
                seen.add(pid)
                roster[pid] = (group, person['firstName']['default'] + ' ' +
                               person['lastName']['default'])
        history = []
        for game in windows[team]:
            predictions = list(estimates(history, game['id'], team)) if len(history) >= 12 else []
            box = boxes[game['id']]
            check(box['id'] == game['id'] and teams(box) == teams(game)
                  and start(box) == start(game) and box['gameState'] in ('OFF', 'FINAL')
                  and box['season'] == 20262027 and box['gameType'] == 2,
                  f'History conflict {game["id"]}')
            actual = appearances(box, team)
            for pred, draws, pool in predictions:
                pid = pred['player_id']
                y = actual[pid][1] if pid in actual and actual[pid][0] == pred['role'] else None
                trial = dict(**pred, start_utc=game['startTimeUTC'], actual=y,
                             status='scored' if y is not None else 'no matching role')
                for prefix, samples in [('', draws), ('role_', pool)]:
                    scores = score(samples, y, pred['line']) if y is not None else {}
                    for metric in ('brier', 'crps', 'mae', 'mse'):
                        trial[prefix + metric] = scores.get(metric)
                trials.append(trial)
            history.append(actual)
        for pred, draws, _ in estimates(history, target['id'], team):
            pid = pred['player_id']
            if pid not in roster or roster[pid][0] != pred['role']:
                excluded.append([team, pid, 'missing or changed roster role'])
                continue
            condition = 'starts in goal' if pred['role'] == 'goalies' else 'plays positive ice time'
            check(str(pid).isdigit() and str(target['id']).isdigit(),'invalid player or event ID')
            np.savez_compressed(out/'samples'/f"{target['id']}_{pid}.npz",counts=draws.astype('<i4'))
            rows.append(dict(**pred, player=roster[pid][1], start_utc=target['startTimeUTC'],
                             cutoff_utc=cutoff.isoformat(), status='HOLD',
                             limitations=f'HOLD | conditional if player {condition} | availability stale, '
                                         'lineup unverified | empirical history only, no matchup adjustment'))
    summary = []
    for market, line in LINES.items():
        selected = [r for r in trials if r['market'] == market]
        valid = [r for r in selected if r['actual'] is not None]
        stats = dict(market=market, line=line, candidates=len(selected), n=len(valid),
                     void=len(selected)-len(valid), games=len({r['event'] for r in valid}),
                     teams=len({r['team'] for r in valid}), status='HOLD retrospective')
        for prefix in ('', 'role_'):
            for metric in ('brier', 'crps', 'mae', 'mse'):
                val = float(np.mean([r[prefix + metric] for r in valid])) if valid else None
                if metric == 'mse':
                    metric, val = 'rmse', math.sqrt(val) if valid else None
                stats[prefix + metric] = val
        summary.append(stats)
    check(clock() < lock, 'Run crossed start')
    write_csv(out / 'backtest.csv', summary)
    write_csv(out / 'backtest_details.csv', trials)
    write_csv(out / 'rows.csv', rows)
    metadata = dict(opened_utc=opened.isoformat(), cutoff_utc=cutoff.isoformat(),
                    completed_utc=clock().isoformat(), numpy=np.__version__,
                    code_sha256=digest(Path(__file__).read_bytes()), seed=SEED, draws=DRAWS,
                    rng='PCG64, first 15 SHA256 hex digits of seed/eventNumber/team/playerId/market',
                    windows={t: [g['id'] for g in games] for t, games in windows.items()},
                    targets={t:g['id'] for t,g in targets.items()}, roster_exclusions=excluded,
                    unsupported=[[t,m] for t in targets for m in LINES
                                 if not any(r['team']==t and r['market']==m for r in rows)],
                    scope='HOLD. Official box counts including OT. Generic lines only. '
                          'Prior 18 club finals. At least five skater games or two goalie starts '
                          'plus participation in last five. Empirical player counts shrunk with four '
                          'team role pseudo-games. Draws are marginal, tails bounded by history.',
                    validation='Last six club games expanding from 12. Current retrieval, no historical '
                               'availability snapshots. Live roster filter excluded from replay. '
                               'Score matching participation only. role_ is team role empirical baseline. '
                               'Correlated player rows and short windows, no qualification.')
    (out / 'nhl_manifest.json').write_text(json.dumps(metadata, indent=2))
