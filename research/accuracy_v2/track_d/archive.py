"""Rebuild untimed NFL discovery and bind retrospective CBB references only."""
import csv
from hashlib import sha256
from pathlib import Path

from ..select_pick import devig_power
from .evidence import implied, number, require, time

ROOT = Path(__file__).resolve().parents[3]
DISCOVERY = '7e282d76e58453440b58d29951714e54f0f633306f672063ef3c94f4ea7bca5f'
FROZEN = '44d7f93a138626b9c96d7c86ed94209ed801a10cb8e50ca3b4cb532cf9c57775'
RECONSTRUCTION = '146cab090f3ec3427246c5c72a28dc1ecc9e923608f26ac371db5078200f9f1e'
DRAWS = 'b2c56c80368476949a6e3188aae6212217c34128b5267a913b561417f759003b'
CBB_REF = 'b40f299769433b651ed4a2945179d8ddf108bea2952cdc8bc865bbdd4a2588c7'
ASOF = '2026-12-19T18:01:16Z'
SOURCE = 'sportsdataverse/hoopR-mbb-data@6b2777b4f967b67d5fe8c97c3b48288e80be1a58'


def pinned(path, expected):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, 'archive epoch mismatch')
    return list(csv.DictReader(raw.decode().splitlines()))


def totals():
    return pinned(ROOT / 'research/council_baseline/totals.csv',
                  '0ef24a890d195c3a2149d71ef6c218c0c77978e15678ce3182a824b46d5d7995')


def nfl_history():
    """One away ML record per decisive regular game. No fitted model or issue clocks."""
    qbs = pinned(ROOT / 'data/nfl/qb_margin_v1/fit_02/qb_oof_predictions.csv',
                 '9f1fdd0e7f0fbec6ac2ed6e0f70150e299ef753bdf352f5f46c89bda13ef8b4d')
    markets = pinned(ROOT / 'data/research/cross_sport/sources/nflverse_reg_2023_2025.csv',
                     'fa0dd06dee3d1397b33bc5986827a47658e54d1775a12165e44ca5b2e926400d')
    games = {r['game_id']: r for r in qbs}
    require(len(games) == len(qbs), 'duplicate QB record')
    result, seen = [], set()
    for row in markets:
        if row['market'] != 'moneyline':
            continue
        key = row['game_id']
        require(key not in seen and key in games, 'duplicate or unbound game')
        seen.add(key)
        qb = games[key]
        home, away = int(row['home_score']), int(row['away_score'])
        margin = home-away
        require(row['game_type'] == 'REG' and qb['arm'] == 'qb' and
                key == f"{row['season']}_{int(row['week']):02}_{row['away_team']}_{row['home_team']}"
                and (number(qb['home_margin']), number(qb['total_points'])) ==
                (margin, home+away), 'fixture or final mismatch')
        if not margin:
            require(key == '2025_04_GB_DAL', 'unexpected tie')
            continue
        require(number(qb['home_win']) == (margin > 0), 'home indicator')
        p = 1-number(qb['p_home'])
        # This historical study used power de-vig. PR207 totals used proportional.
        q, _ = devig_power([1/implied(row[k]) for k in ('opposite_odds', 'side_odds')])
        y = int(margin < 0)
        require(0 < p < 1 and 0 < q < 1, 'invalid probability')
        result.append(dict(
            event_id=key, season=row['season'], week=row['week'], gameday=row['gameday'],
            home=row['home_team'], away=row['away_team'], home_score=home, away_score=away,
            home_margin=margin, product='ML', side='away', settlement='FULL_GAME_OT_REGULAR',
            outcome=y, model_prob=p, market_prob=q, market_method='power',
            away_american=row['opposite_odds'], home_american=row['side_odds'],
            model_brier=(p-y)**2, market_brier=(q-y)**2, gap_pp=100*(p-q),
            in_cohort=.04 <= abs(p-q) < .12, binding='UNTIMED_DISCOVERY',
            qualification_credit=0))
    require(len(seen) == 816 and len(result) == 815 and
            sum(r['in_cohort'] for r in result) == 368, 'changed NFL cohort')
    return sorted(result, key=lambda r: r['event_id'])


def cbb_history(rows=None):
    """Bind the recovered reference data to the frozen forecasts. Never upgrade status."""
    anchor = {r['id']: r for r in totals() if r['league'] == 'CBB'}
    frozen = pinned(Path(__file__).with_name('cbb_reference.csv'), CBB_REF)
    reference = {x['id']: x for x in frozen}
    if rows is None:
        rows = frozen
    result, seen, teams = [], set(), set()
    for r in rows:
        key = r['id']
        require(key in anchor and key not in seen, 'duplicate or unknown fixture')
        seen.add(key)
        base = anchor[key]
        require(all(r[k] == base[k] for k in ('game', 'forecast', 'start'))
                and r['binding'] == 'RECONSTRUCTED_REFERENCE_ONLY'
                and r['feature_source'] == SOURCE and r['feature_asof_utc'] == ASOF
                and time(ASOF) < time(base['forecast']) < time(base['start'])
                and time(base['capture']) < time(base['forecast']), 'invalid reference binding')
        counts = {}
        for side in ('home', 'away'):
            team = r[side+'_team_id']
            ids = r[side+'_history'].split('|')
            require(team.isdigit() and team not in teams and len(ids) == len(set(ids)) == 5 and
                    all(i.isdigit() and 'CBB:'+i not in anchor for i in ids), 'history mismatch')
            teams.add(team)
            counts[side+'_n'] = len(ids)
        require(len(r['draw_hash']) == 64 and all(c in '0123456789abcdef' for c in r['draw_hash'])
                and min(number(r[k]) for k in ('pregame_pace','pregame_efficiency','projected_total')) > 0,
                'incomplete features')
        w, p, l = (int(r[k+'_draws']) for k in ('win', 'push', 'loss'))
        require(min(w, p, l) >= 0 and w+p+l == 100000 and w+l > 0
                and abs(w/(w+l)-number(base['model_p'])) < 1e-12, 'conditional forecast mismatch')
        require(r == reference[key], 'unverified reference change')
        result.append(dict(**r, **counts, call=base['call'], conditional_p=base['model_p'],
                           original_consumption_verified=False, qualification_credit=0))
    require(len(seen) == len(anchor) == 33, 'incomplete CBB slate')
    return sorted(result, key=lambda r: r['id'])
