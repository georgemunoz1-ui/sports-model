"""Frozen diagnostic replay. No credentials, live inputs or persistent writes."""
import json
from statistics import fmean

from .archive import totals, nfl_history, cbb_history, CBB_REF, DISCOVERY

from .evidence import replay, require


def report():
    rows = totals()
    history = nfl_history()
    band = [r for r in history if r['in_cohort']]
    features = cbb_history()
    matched = [r for r in rows if r['matched'] == 'True']
    require(len({r['id'] for r in rows}) == len(rows) == 54 and len(matched) == 34,
            'baseline mismatch')
    return dict(schema='track_d.audit.v1',
                input_sha256='0ef24a890d195c3a2149d71ef6c218c0c77978e15678ce3182a824b46d5d7995',
                nfl=dict(archive_sha256=DISCOVERY, decisive=len(history), cohort=len(band),
                         binding='UNTIMED_DISCOVERY',
                         model_brier=fmean(x['model_brier'] for x in band),
                         market_brier=fmean(x['market_brier'] for x in band)),
                cbb=dict(reference_sha256=CBB_REF, reconstructed=len(features),
                         verified_consumption=sum(r['original_consumption_verified'] for r in features)),
                evaluation=dict(status='BLOCKED', scores=None, evidence_added=0,
                                reasons=['UNTIMED_NFL', 'RECONSTRUCTED_CBB',
                                         'UNAUTHENTICATED_QUOTES', 'NO_PREGAME_CHALLENGER_FREEZE']),
                scope='ARCHIVED_DIAGNOSTIC', excluded_unmatched=len(rows)-len(matched),
                status='RED/HOLD', selection='NO_PICK', action_authority=False,
                market_overlay=False, official_units=0, qualification_credit=0,
                automatic_promotion=False, authenticated=False, **replay(matched))


if __name__ == '__main__':
    print(json.dumps(report(), sort_keys=True, allow_nan=False))
