"""Explain holds using evidence from the same attempt. Never modify model inputs."""
import json
import hashlib
import os
from pathlib import Path


def reasons(stages,day):
    out={}
    for name in ('cbb','cfb','nba','nhl','nfl','mlb','wnba','mls'):
        try:
            rid=os.environ['GITHUB_RUN_ID']
            attempt=os.environ['GITHUB_RUN_ATTEMPT']
            folder=Path(stages)/f'evidence-{name}-{day}-{rid}-{attempt}'
            manifest=json.loads((folder/'stage_manifest.json').read_bytes())

            def load(path):
                raw=(folder/path).read_bytes()
                if hashlib.sha256(raw).hexdigest()!=manifest[path]:
                    raise ValueError('wrong digest')
                return json.loads(raw)

            r=load('stage_receipt.json')
            if (r['stage'],r['date'],str(r['run_id']),str(r['run_attempt']),r['code_sha']) != (
                    name,day,rid,attempt,os.environ['GITHUB_SHA']):
                continue
            if r['status']!='VERIFIED_NATIVE_OUTPUT':
                out[name.upper()]=r['status']+' '+str(r.get('reason',''))
            for row in r.get('fixture_dispositions',[]):
                if row['disposition']!='FORECAST_GENERATED':
                    out[row['event_id']]=row.get('identity_hold_reason') or row['disposition']
            if r.get('availability_holds')=='availability-holds.json':
                for row in load('availability-holds.json'):
                    out[row['event_id']]=' · '.join(filter(None,[
                        row.get('reason'),(row.get('source_hold') or {}).get('reason')]))
        except (ValueError,TypeError,KeyError,OSError,AttributeError):
            continue
    return out


def context(g, holds):
    if g.get('kind')=='Native pairs':
        return 'Native pair verification passed'
    if g.get('meta',{}).get('native_total_hold'):
        return 'QB winner only · '+g['meta']['native_total_hold']
    league=g['league']
    primary='CFB' if league in ('FBS','FCS') else league
    return holds.get(league+':'+g['id']) or holds.get(primary) or 'No verified native pair file for this event'
