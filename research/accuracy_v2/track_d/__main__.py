"""Frozen diagnostic replay. No credentials, live inputs or persistent writes."""
import csv
import json
from hashlib import sha256
from pathlib import Path

from .evidence import replay, require


def report():
    raw = (Path(__file__).resolve().parents[2] / 'council_baseline' / 'totals.csv').read_bytes()
    require(sha256(raw).hexdigest() ==
            "0ef24a890d195c3a2149d71ef6c218c0c77978e15678ce3182a824b46d5d7995",
            "unexpected baseline epoch")
    rows = list(csv.DictReader(raw.decode('utf-8').splitlines()))
    matched = [r for r in rows if r['matched'] == 'True']
    require(len({r['id'] for r in rows}) == len(rows) == 54 and len(matched) == 34,
            'baseline mismatch')
    return dict(schema='track_d.audit.v1', input_sha256=sha256(raw).hexdigest(),
                scope='ARCHIVED_DIAGNOSTIC', excluded_unmatched=len(rows)-len(matched),
                status='RED/HOLD', selection='NO_PICK', action_authority=False,
                market_overlay=False, official_units=0, qualification_credit=0,
                automatic_promotion=False, authenticated=False, **replay(matched))


if __name__ == '__main__':
    print(json.dumps(report(), sort_keys=True, allow_nan=False))
