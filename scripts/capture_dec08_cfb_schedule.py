"""Retain the ESPN FBS/FCS schedule coverage for December 8, 2026 Pacific."""
import argparse
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

DATE = '2026-12-08'
PACIFIC = ZoneInfo('America/Los_Angeles')
SCAN = ('20261207', '20261208', '20261209')
CONTROLS = ('20261205', '20261212')
GROUPS = {'80': 'FBS', '81': 'FCS'}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def fetch(output, target):
    name, url = target
    for attempt in range(2):
        try:
            with urlopen(Request(url, headers={'User-Agent':'sports-model-research/1.0'}), timeout=18) as r:
                raw = r.read()
                if r.status != 200:
                    raise ValueError('HTTP '+str(r.status))
            relative = 'raw/'+name+'.json'
            (output/relative).write_bytes(raw)
            receipt = dict(file=relative, url=url, retrieved_at_utc=utc_now(),
                           sha256=hashlib.sha256(raw).hexdigest(), attempt=attempt+1)
            return name, (receipt,json.loads(raw))
        except (OSError,ValueError) as exc:
            error = str(exc)
            if attempt == 0:
                time.sleep(0.5)
    return name, (dict(url=url,error=error,retrieved_at_utc=utc_now()),None)


def run(output):
    (output/'raw').mkdir(parents=True,exist_ok=True)
    targets=[]
    for gid in GROUPS:
        targets.append((gid, f'https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/seasons/2026/types/2/groups/{gid}?lang=en&region=us'))
        for day in SCAN+CONTROLS:
            targets.append((gid+'-'+day, f'https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?dates={day}&groups={gid}&limit=1000'))
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses=dict(pool.map(lambda item: fetch(output,item), targets))
    scopes={}
    for gid,name in GROUPS.items():
        event_ids={}
        counts={}
        try:
            meta=responses[gid][1]
            if not meta or str(meta['id'])!=gid or meta['name']!=name:
                raise ValueError('Group identity could not be verified')
            for date in SCAN+CONTROLS:
                data=responses[gid+'-'+date][1]
                if (not data or data.get('error') or data.get('errors') or data.get('groups')!=[gid]
                        or not data.get('leagues') or data['leagues'][0]['slug']!='college-football'
                        or data['leagues'][0]['season']['year']!=2026):
                    raise ValueError('Invalid group, season or scoreboard response on '+date)
                events=data['events']
                if not isinstance(events,list) or len(events)>=1000 or (date in CONTROLS and not events):
                    raise ValueError('Truncated response or empty comparison date '+date)
                counts[date]=len(events)
                if date not in SCAN:
                    continue
                for row in events:
                    eid=str(row['id'])
                    start=datetime.fromisoformat(row['date'].replace('Z','+00:00'))
                    if start.tzinfo is None or not eid.isdecimal() or row.get('timeValid',True) is False:
                        raise ValueError('Missing or ambiguous kickoff')
                    if eid in event_ids and event_ids[eid]!=start:
                        raise ValueError('Conflicting kickoff time')
                    event_ids[eid]=start
            included=sorted(eid for eid, start in event_ids.items() if start.astimezone(PACIFIC).date().isoformat()==DATE)
            scopes[name]=dict(status='VERIFIED_PROVIDER_SCOPE',event_ids=included,group_id=gid,response_counts=counts)
        except (ValueError,KeyError,TypeError,IndexError) as exc:
            scopes[name]=dict(status='UNVERIFIED',reason=str(exc),group_id=gid,response_counts=counts)
    results=dict(schema='sports.dec08_cfb_schedule.v1',date=DATE,timezone=PACIFIC.key,source='ESPN scoped Division I scoreboards',
        run_id=os.getenv('GITHUB_RUN_ID'),generated_at_utc=utc_now(),scan_dates=list(SCAN),positive_control_dates=list(CONTROLS),
        scopes=scopes,requests={key:value[0] for key,value in responses.items()})
    (output/'schedule.json').write_text(json.dumps(results,indent=2)+'\n')
    print(json.dumps(scopes,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    run(parser.parse_args().output)
