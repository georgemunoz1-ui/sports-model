"""Read-only daily diagnostics around the pinned current-data contract."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

from harness.current_sports_data import LEAGUES, instant, runtime_readiness, slate_clock


def preflight_dates(as_of=None):
    """Use one Pacific calendar observation, including across 23/25-hour days."""
    today = dt.date.fromisoformat(slate_clock(as_of)['slate_date'])
    return today.isoformat(), (today + dt.timedelta(days=1)).isoformat()


def inspect_runtime(root, as_of=None):
    """Explain the verified snapshot without upgrading any readiness verdict."""
    root = Path(root).resolve()
    pointer = root / 'data/current/runtime.json'
    observed = slate_clock(as_of)['as_of_utc']
    if not pointer.exists():
        return runtime_readiness(root, observed)
    raw = pointer.read_bytes()
    status = runtime_readiness(root, observed)
    if pointer.read_bytes() != raw:
        raise ValueError('RUNTIME_POINTER_CHANGED')
    config = json.loads(raw)
    path = (root / config['status_path']).resolve()
    if not path.is_relative_to(root):
        raise ValueError('STATUS_OUTSIDE_REPOSITORY')
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != config['status_sha256']:
        raise ValueError('CURRENT_STATUS_DIGEST_MISMATCH')
    report = json.loads(data)
    clock = report['clock']
    status['snapshot'] = dict(
        path=config['status_path'], sha256=config['status_sha256'], slate_date=clock['slate_date'],
        checked_date=slate_clock(observed, timezone=clock['slate_timezone'])['slate_date'],
        as_of_utc=clock['as_of_utc'], ttl_hours=config.get('ttl_hours', 6),
        age_seconds=(instant(observed) - instant(clock['as_of_utc'])).total_seconds(),
    )
    # A count of dictionary keys alone cannot detect duplicates or a foreign
    # league displacing a required one. Never turn a stale result into partial.
    if status['status'] == 'CURRENT':
        rows = report['leagues']
        if (len(rows) != len(LEAGUES) or {r['league'] for r in rows} != set(LEAGUES)
                or any(r['forecast_ready'] is not True for r in rows)):
            status['status'] = 'PARTIAL'
            status['snapshot']['reason'] = 'INVALID_LEAGUE_CENSUS_OR_READINESS'
    return status
