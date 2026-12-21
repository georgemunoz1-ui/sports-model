"""Historical diagnostic only. Whitelist pregame fields before handing records to reviewers."""
from datetime import datetime
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / 'data/research'
PRIOR = ROOT / 'score_recalibration_20261204'
CLOSE = ROOT / 'closing_holdout_20261205'


def panel():
    body = (PRIOR/'cbb_replay_inputs.json.gz').read_bytes()
    schedule = (CLOSE/'dec04_pregame_espn_scoreboard.json.gz').read_bytes()
    if (sha256(body).hexdigest() != 'f6bb669edbd170796a6327cd813c5626ac02936bb978b1b2cb037edec51c4bf8'
            or sha256(schedule).hexdigest() != '823c7718992dd0e939e8aa1215a68f65f2277213c784298a75ecef2c2c3930e8'):
        raise ValueError('Unrecognized archives')
    records = json.loads(gzip.decompress(body))
    entries = {}
    for g in json.loads(gzip.decompress(schedule))['events']:
        c = g['competitions'][0]
        if g['status']['type']['name'] != 'STATUS_SCHEDULED':
            raise ValueError('status')
        entries['CBB:'+g['id']] = dict(start=g['date'], neutral=c.get('neutralSite'),
            teams={t['homeAway']: [t['id'], t['team']['displayName']] for t in c['competitors']})
    for product in ['margin','total']:
        for r in records[product+'_evaluation']:
            g = entries[r['event_id']]
            at = datetime.fromisoformat
            if not (at(r['forecast_cutoff']) <= at(r['forecast_at_utc']) < at(g['start'])
                    == at(r['start_time_utc']) and r['market_input'] is False
                    and r['timing']=='PRE_START' and r['settlement']=='FULL_GAME_INCLUDING_OVERTIME'
                    and r['model_id']=='cbb.men.d1.opponent_adjusted_score_residual.v1.research'
                    and r['product']==product and product not in g
                    and math.isclose(math.fsum(r['masses']),1) and min(r['masses'])>=0
                    and len(r['support'])==len(set(r['support']))==len(r['masses'])):
                raise ValueError('invalid pregame law')
            for k in ['forecast_at_utc','forecast_cutoff','model_id','market_input','settlement']:
                if g.setdefault(k,r[k]) != r[k]:
                    raise ValueError('inconsistent metadata')
            g[product]={k:r[k] for k in ('support','masses','forecast_sha256')}
    if len(entries)!=21 or sum('margin' in g and 'total' in g for g in entries.values())!=17:
        raise ValueError('incomplete slate')
    return entries


if __name__=='__main__':
    print(json.dumps(panel(),sort_keys=True))
