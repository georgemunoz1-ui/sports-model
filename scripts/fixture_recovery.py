"""Independent immutable research checkpoints. Never a registration input."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import math
import os
import tempfile

LEAGUES = frozenset('nba nhl nfl cbb cfb mlb mls wnba'.split())
OFF = dict(action_authority=False, official_units=0, qualification='NO_PICK',
           registration_eligible=False, market_overlay=False, publication_eligible=False)


def now():
    return datetime.now(timezone.utc)


def stamp(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('NAIVE_CLOCK')
    return dt


def digest(b):
    return hashlib.sha256(b).hexdigest()


def save(path, data):
    raw = json.dumps(data, sort_keys=True, allow_nan=False).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(raw)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            if path.read_bytes() != raw:
                raise ValueError('CHECKPOINT_CONFLICT')
    return digest(raw)


def qb_total(row):
    # QB direct is a point sensitivity only. No combined residuals,
    # issue, probability, wagering authority or calibration claim.
    if row['model_id'] != 'nfl.integrated_context.qb.v1.research':
        raise ValueError('WRONG_HEAD')
    d = row['diagnostics']
    if d['event']['event_id'] != row['event_id'] or d['selected_arm'] != 'qb':
        raise ValueError('WRONG_PARENT')
    points = {name: float(d['arms'][name]['prediction']['total_points'])
              for name in ('base', 'qb', 'availability', 'combined')}
    if not all(math.isfinite(v) and v > 0 for v in points.values()):
        raise ValueError('BAD_TOTAL')
    return dict(qb_direct_points=points['qb'], diagnostic_heads=points,
                combined_minus_qb=points['combined'] - points['qb'],
                total_contract='HELD', combined_promotion=False)


def journal(root, receipt, clock=now):
    league = receipt['stage']
    if league not in LEAGUES:
        return
    out = root / 'recovery-journal'
    binding = {k: receipt.get(k) for k in ('stage','date','code_sha','run_id','run_attempt','card_sha256')}
    rows = {}
    raw = None
    if receipt.get('card') and receipt.get('provenance_sha256') and receipt['status'] != 'BLOCKED_OR_FAILED':
        path = (root / receipt['card']).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError('CARD_PATH')
        raw = path.read_bytes()
        if digest(raw) != binding['card_sha256']:
            raise ValueError('CARD_DIGEST')
        for row in json.loads(raw)['forecasts']:
            if row['event_id'] in rows:
                raise ValueError('DUPLICATE_EVENT')
            rows[row['event_id']] = row
    verified = set(receipt.get('verified_event_ids', []))
    census = set(rows) | verified
    for file, field in [('fixture_inventory.json','fixtures'),('schedule.json','games')]:
        if (root/file).is_file():
            census.update(r['event_id'] for r in json.loads((root/file).read_bytes())[field])
    census.update(r['event_id'] for r in receipt.get('fixture_dispositions', []))
    census.update(receipt.get('missing_pregame_ids', []))
    index = {}
    for eid in sorted(census):
        key = digest(eid.encode())
        path = out / (key + '.json')
        try:
            if path.exists():
                data = json.loads(path.read_bytes())
                if data['binding'] != binding or data['event_id'] != eid or any(data[k] != v for k,v in OFF.items()):
                    raise ValueError('INVALID_BINDING')
                if data.get('forecast') != rows.get(eid) and data['state']=='RETAINED':
                    raise ValueError('INVALID_ROW')
                index[eid] = [data['state'], digest(path.read_bytes())]
                continue
            data = dict(binding=binding, event_id=eid, state='HELD', **OFF)
            if eid in verified and eid in rows:
                row = rows[eid]
                if row.get('action_authority') is not False:
                    raise ValueError('UNVERIFIED_AUTHORITY')
                data.update(state='RETAINED', forecast=row)
                if league == 'nfl':
                    try:
                        if clock() < stamp(row['start_time_utc']):
                            probe = qb_total(row)
                            at = clock()
                            if at < stamp(row['start_time_utc']):
                                data['sensitivity'] = dict(created=at.isoformat(), **probe)
                    except (KeyError, ValueError, TypeError) as exc:
                        data['total_hold'] = str(exc)
            else:
                data['reason'] = receipt['status']
            index[eid] = [data['state'], save(path, data)]
        except Exception as exc:
            index[eid] = ['ERROR', type(exc).__name__ + ':' + str(exc)]
    summary = dict(binding=binding, events=index, **OFF)
    if any(v[0] == 'ERROR' for v in index.values()):
        key = digest(json.dumps(index, sort_keys=True).encode())
        save(out/('incomplete-' + key + '.json'), summary)
    else:
        save(out/'index.json', summary)
