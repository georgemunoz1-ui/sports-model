"""Shadow-only regular-season scores from a retained same-run recovery artifact.

No network, native import, or change to CFB_OFFLINE_ONLY visual dispositions.
Use one division at a time. A failed binding holds just that track.
"""
from datetime import date, timezone
from pathlib import Path

from scripts import daily_cfb_scope as scope
from scripts import daily_card_workflow as daily
from scripts import slate_draws as source


def require(ok, why):
    if not ok:
        raise ValueError('CFB_HISTORY_' + why)


def read_rows(path):
    import pyarrow.parquet as pq
    fields = ('game_id season season_type start_date start_time_tbd completed neutral_site '
              'home_id away_id home_division away_division home_points away_points')
    return pq.read_table(path, columns=fields.split()).to_pylist()


def extract(rows, targets, league, excluded, season, captured):
    """Require exact schedule bindings before exposing same-division history."""
    pending = {g['id']: g for g in targets}
    require(league in ('FBS', 'FCS') and pending and len(pending) == len(targets), 'TRACK')
    require(set(pending) <= excluded, 'TARGET_EXCLUSION')
    seen, games, members, starts = set(), {}, set(), set()
    for row in rows:
        if (row['home_division'], row['away_division']) != (league.lower(),)*2:
            continue
        require(row['season'] == season and all(type(row[k]) is int and row[k] > 0
                for k in ('game_id', 'home_id', 'away_id')), 'IDENTITY')
        key, h, a = (str(row[k]) for k in ('game_id', 'home_id', 'away_id'))
        require(key not in seen and h != a, 'DUPLICATE')
        seen.add(key)
        if key not in pending and (key in excluded or row['season_type'] != 'regular'
                                   or row['completed'] is not True):
            continue
        kick = daily.instant(row['start_date'])
        require((h, a, kick) not in starts and row['start_time_tbd'] is False
                and type(row['neutral_site']) is bool, 'TIME_OR_SITE')
        starts.add((h, a, kick))
        if key in pending:
            g = pending.pop(key)
            require(g['league'] == league and (g['hid'], g['aid']) == (h, a)
                    and g['neutral'] is row['neutral_site'] and daily.instant(g['start']) == kick
                    and row['completed'] is False and captured < kick, 'FIXTURE')
            continue
        x, y = row['home_points'], row['away_points']
        require(kick < captured and all(type(n) is int and 0 <= n < 1000 for n in (x,y))
                and x != y, 'FINAL')
        games[key] = (h, a, x, y, row['neutral_site'], kick.astimezone(timezone.utc).isoformat())
        members.update((h, a))
    require(not pending, 'FIXTURE_MISSING')
    require(len(games) >= 24, 'INSUFFICIENT_REGULAR_FINALS')
    return games, members


def history(stages, card, league, excluded, built, parent=None):
    """Return the same triple as freeze.history. Never call online supplemental inputs."""
    try:
        context = scope._context() if parent is None else {
            'GITHUB_RUN_ID':parent['run'], 'GITHUB_SHA':parent['revision'],
            'VALIDATED_ATTEMPT':parent['attempt'], 'GITHUB_RUN_ATTEMPT':parent['attempt']}
        run, attempt = context['GITHUB_RUN_ID'], context['GITHUB_RUN_ATTEMPT']
        day = card['day']
        year = date.fromisoformat(day).year
        require(stages and card['run'] == run and card['revision'] == context['GITHUB_SHA']
                and card['authority'] is False and daily.instant(card['built']) == built
                and built.astimezone(daily.PACIFIC).date().isoformat() == day, 'PARENT')
        root = Path(stages) / f'evidence-raw-recovery-{day}-{run}-{attempt}' / day / 'recovery'
        report, start, created, binding = scope._bundle(root, 'recovery', day, built, context)
        src, = [r for r in report['binary_sources'] if r.get('name') == 'cfb_current.parquet']
        url = ('https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/main/'
               f'schedules/parquet/cfb_schedules_{year}.parquet')
        captured = scope._fresh(src['retrieved_at_utc'], built)
        path = root / 'binary/cfb_current.parquet'
        require(src['status'] == 'CAPTURED' and src['path'] == 'binary/cfb_current.parquet'
                and src['url'] == url and start <= captured <= created
                and src['sha256'] == daily.digest(path)
                and src.get('expected_sha256') in (None,src['sha256']), 'SOURCE')
        targets = [g for g in card['games'] if g['league'] == league and not g.get('archive')]
        games, members = extract(read_rows(path), targets, league, excluded, year, captured)
        proof = dict(binding, source_sha256=src['sha256'], cutoff=captured.isoformat(),
                     season=year, failed_teams=[], finals=len(games), division=league,
                     sha256=source.sha(source.packed(games)), mode='offline_same_attempt_v1')
        return games, members, proof
    except (ImportError, OSError, TypeError, ValueError, KeyError, RuntimeError,
            AttributeError, OverflowError) as exc:
        raise ValueError(f'CFB_OFFLINE_HOLD {type(exc).__name__}: {exc}') from exc
