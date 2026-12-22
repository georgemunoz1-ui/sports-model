"""Offline CFB research only. Explicit initialization, atomic snapshot admission."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import numpy as np

from scripts import slate_draws as draws

LEAGUES = ('FBS', 'FCS')
VERSION = 'cfb.event_history.v2.offline'
HOLD = 'CFB_HOLD: historical pairs are offline only. No qualified bowl distribution.'


def clock(s):
    if not isinstance(s, str):
        raise ValueError('missing clock')
    value = datetime.fromisoformat(s.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('naive clock')
    return value.astimezone(timezone.utc)


def digest(value):
    return sha256(draws.packed(value)).hexdigest()


def identity(event):
    keys = ('league', 'id', 'hid', 'aid', 'start', 'neutral')
    result = {k: event[k] for k in keys}
    if (result['league'] not in LEAGUES or type(result['neutral']) is not bool
            or not all(isinstance(result[k], str) and result[k].isascii() and result[k].isdigit()
                       for k in ('id', 'hid', 'aid')) or result['hid'] == result['aid']):
        raise ValueError('invalid college event')
    result['start'] = clock(result['start']).isoformat()
    return result


def initialize(path):
    """One registry per research project, retained across days, hosts and card revisions."""
    path = Path(path)
    path.touch(exist_ok=False)
    db = sqlite3.connect(path)
    try:
        db.execute('''CREATE TABLE snapshots(
            seq INTEGER PRIMARY KEY, event TEXT, snapshot TEXT, pin TEXT, marker TEXT,
            UNIQUE(event, snapshot))''')
    finally:
        db.close()


def admit(path, event, snapshot, model, history, home, away, marker=None):
    """Hash actual inputs and canonical draws. Never take caller-supplied output hashes."""
    event = identity(event)
    key = event['league'] + ':' + event['id']
    when = clock(snapshot)
    if when >= clock(event['start']) or not history or not model:
        raise ValueError('missing history, model or pregame cutoff')
    home, away = np.asarray(home), np.asarray(away)
    if (home.shape != away.shape or home.ndim != 1 or not home.size
            or any(x.dtype.kind not in 'iu' or x.min() < 0 or x.max() > 999 for x in (home,away))
            or (home == away).any()):
        raise ValueError('invalid final score pairs')
    pairs = np.column_stack((home,away)).astype('<i4')
    pin = dict(event=event, model=model, history_sha256=digest(history),
               draw_sha256=sha256(pairs.tobytes()).hexdigest(), count=len(pairs))
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw', uri=True)
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            last = db.execute('SELECT snapshot,pin,marker FROM snapshots WHERE event=? ORDER BY seq DESC LIMIT 1',
                              (key,)).fetchone()
            if last:
                old = json.loads(last[1])
                if when < clock(last[0]):
                    raise ValueError('snapshot regression')
                if when == clock(last[0]):
                    if old == pin and marker == json.loads(last[2]):
                        return pin
                    raise ValueError('conflicting immutable snapshot')
                if old != pin:
                    if not (isinstance(marker, dict) and set(marker) == {'before','after','reason','recorded'}
                            and marker['before'] == digest(old) and marker['after'] == digest(pin)
                            and isinstance(marker['reason'], str) and marker['reason'].strip()
                            and clock(last[0]) < clock(marker['recorded']) <= when):
                        raise ValueError(f'CFB_UNMARKED_CUTOVER {key} before={digest(old)} after={digest(pin)}')
                elif marker is not None:
                    raise ValueError('unexpected cutover')
            elif marker is not None:
                raise ValueError('cutover without parent')
            db.execute('INSERT INTO snapshots(event,snapshot,pin,marker) VALUES (?,?,?,?)',
                       (key, when.isoformat(), draws.packed(pin), draws.packed(marker)))
    finally:
        db.close()
    return pin


def diagnostic(path, event, snapshot, schedules, marker=None):
    """One frozen schedule per participant. No acquisition or other games on the card."""
    game = identity(event)
    season = draws.season_for(game['league'], game['start'])
    history = {}
    for team in sorted((game['hid'],game['aid'])):
        raw, receipt = schedules[team]
        data = json.loads(raw)
        if (sha256(raw).hexdigest() != receipt['sha256'] or str(data['team']['id']) != team
                or int(data['season']['year']) != season):
            raise ValueError('schedule binding')
        clock(receipt['retrieved'])
        rows = draws.clean(data, receipt, season, {game['id']}, clock(snapshot))
        if not rows:
            raise ValueError('empty team history')
        for k,row in rows.items():
            if team not in row[:2] or history.setdefault(k,row) != row:
                raise ValueError('conflicting fixture')
    fitted = draws.fit(game['league'], [history[k] for k in sorted(history)], set())
    mu,pool,_,_ = fitted(game)
    seed = int(digest([game,VERSION,history,draws.N])[:16],16)
    idx = np.random.default_rng(seed).choice(len(pool),size=draws.N,p=draws.tilt(pool,mu))
    pin = admit(path,game,snapshot,VERSION,history,*pool[idx].T,marker)
    return dict(pin=pin, seed=seed, diagnostic_only=True, action_authority=False, official_units=0)


def check_week_scope(rows):
    for row in rows:
        phase = str(row.get('season_type', '')).strip().lower()
        if int(row['week']) != 1:
            if phase in ('postseason','post','3'):
                raise ValueError('CFB_POSTSEASON_HOLD: regular-season weekly state cannot score bowls')
            continue
        if phase in ('postseason','post','3'):
            raise ValueError('CFB_POSTSEASON_WEEK_RESET_HOLD: no approved bowl arm')
        if phase not in ('regular','regular season','2'):
            raise ValueError('CFB_WEEK_ONE_PHASE_UNVERIFIED')
        raise ValueError('USE_REGISTERED_WEEK1_SELECTED_ARM')
