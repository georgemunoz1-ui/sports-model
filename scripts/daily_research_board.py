"""Render the verified daily readback, including missing and withheld fixtures.

Only a presentation of existing evidence. No production inputs, registry or odds.
"""
from html import escape
from math import isfinite


def cell(value):
    text = ' '.join(str(value).split())
    return escape(text).replace('|', '&#124;').replace('[', '&#91;').replace('!', '&#33;')


def numeric(x):
    return type(x) in (int, float) and isfinite(x)


def display(league, row):
    if not row.get('winner_draws'):
        reason = row.get('reason') or row.get('disposition') or 'No verified forecast'
        source = row.get('availability_source_hold')
        return 'HOLD', '—', f'{reason} · {source}' if source and source != reason else reason
    if league == 'cbb':
        p, margin, total = (row.get(k) for k in ('home_win', 'home_margin', 'total'))
        if not all(map(numeric, (p, margin, total))) or not 0 <= p <= 1 or total < abs(margin):
            return 'HOLD', '—', 'Invalid probability or projection'
        winner = 'Even' if p == .5 else row['home'] if p > .5 else row['away']
        return f'{winner} {max(p, 1-p):.1%}', f'{margin:+.2f} / {total:.2f}', 'Research only'
    p, winner = row.get('model_p'), row.get('model_winner')
    if not winner or not numeric(p) or not 0 <= p <= 1:
        return 'HOLD', '—', 'Winner fields unavailable'
    return f'{winner} {p:.1%}', '—', row.get('paired_score_reason') or 'Winner shown only'


def render(report):
    lines = ['', '## Retained forecasts and holds · RED/HOLD · NO_PICK · 0 units',
             '', 'ML and scoring evidence only. Lines and dissent are examined separately after the blind review. No registration.',
             '', '| League | Event | Away at home | ML | Home margin / total | ATS | Total | Disagreement | Evidence |',
             '|---|---|---|---|---|---|---|---|---|']
    for league, stage in report['stages'].items():
        if league.startswith('raw-'):
            continue
        rows = stage.get('fixture_rows') or []
        scope = stage.get('provider_scope') or {}
        fixtures = scope.get('fixtures') or {}
        def emit(eid, matchup, winner, projections, reason):
            # Never infer settlement probabilities from means or binary draws.
            pts = league == 'cbb' and winner != 'HOLD' and projections != '—'
            status = 'HOLD · line pending' if pts else 'HOLD · no verified product'
            split = ('EPM pending · UNAVAILABLE' if league == 'nba'
                     else 'UNAVAILABLE · post-review comparison required')
            fields = (league.upper(), eid, matchup, winner, projections,
                      status, status, split, reason)
            lines.append('| ' + ' | '.join(map(cell, fields)) + ' |')
        seen = set()
        for row in rows:
            eid = row['event_id']
            if eid in seen:
                raise ValueError('DUPLICATE_BOARD_EVENT')
            seen.add(eid)
            emit(eid, f"{row.get('away') or '?'} at {row.get('home') or '?'}", *display(league, row))
        # NFL and CFB can have native keys distinct from provider keys. Do not
        # equate unrelated identities or count the same fixture twice.
        if not rows or league in ('nba', 'nhl', 'mlb', 'wnba', 'mls'):
            for eid, item in fixtures.items():
                if eid not in seen:
                    emit(eid, f'{item[4]} at {item[3]}', 'HOLD', '—',
                         'Missing native row · ' + stage['receipt_status'])
        elif fixtures and len(fixtures) != len(rows):
            emit('Scope', 'Identity reconciliation required', 'HOLD', '—',
                 f'{len(fixtures)} provider / {len(rows)} native rows')
        if not rows and not fixtures:
            emit('—', '—', '—', '—', stage['receipt_status'])
    return lines
