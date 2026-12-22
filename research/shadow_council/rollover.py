"""Read prior-day primary from this repository. Runs inside the existing daily cadence."""
from datetime import date,timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from .freeze import CLOCK, POLICY, now, live, read, require, source
from .grade import run

PINS=Path(__file__).with_name('pilot.json')


def api(path):
    return subprocess.check_output(['gh','api','repos/'+os.environ['GITHUB_REPOSITORY']+'/actions/'+path])


def primary(day):
    if day=='2026-12-21':
        return read(PINS)['primary']
    choices=[]
    # Only reviewed daily runs on the default branch can supply routine comparisons.
    page=1
    while True:
        records=json.loads(api(f'artifacts?per_page=100&page={page}'))['artifacts']
        for a in records:
            match=re.fullmatch('council-shadow-'+day+r'-(\d+)-(\d+)',a['name'])
            if not match:
                continue
            wf=a['workflow_run']
            if (wf['head_branch']=='main' and wf['head_repository_id']==wf['repository_id']
                    and str(wf['id'])==match[1]):
                run=json.loads(api('runs/'+match[1]+'/attempts/'+match[2]))
                if (run['path']!='.github/workflows/council-lab.yml' or
                        run['event'] not in ('workflow_run','workflow_dispatch') or
                        run['head_sha']!=wf['head_sha'] or str(run['run_attempt'])!=match[2]):
                    continue
                choices.append(dict(artifact=a['id'],run=match[1],attempt=match[2],
                    digest=a['digest'],revision=wf['head_sha'],created=a['created_at']))
        if len(records)<100 or all(CLOCK(v['created_at']).astimezone(live.PT).date().isoformat()<day
                                   for v in records):
            break
        page+=1
        require(page<=40,'incomplete archive search')
    return min(choices,key=lambda x:(CLOCK(x['created']),x['artifact'])) if choices else None


def fetch(pin,root,day):
    path=root/'archive.zip'
    path.write_bytes(api(f"artifacts/{pin['artifact']}/zip"))
    require('sha256:'+source.sha(path.read_bytes())==pin['digest'],'artifact digest')
    with ZipFile(path) as z:
        names=set()
        for item in z.infolist():
            name=item.filename
            require(name not in names and (root/name).resolve().is_relative_to(root.resolve()),
                    'invalid archive member')
            names.add(name)
            if name in ('freeze.json','laws.json') or name.startswith('snapshot/'):
                z.extract(item,root)
    f=read(root/'freeze.json')
    require(f['day']==day and f['run']==pin['run'] and f['attempt']==pin['attempt']
            and f['revision']==pin['revision'] and CLOCK(f['issued'])<=CLOCK(pin['created']),
            'workflow binding')
    digest=source.sha((root/'freeze.json').read_bytes())
    require(pin.get('freeze_sha256',digest)==digest,'pilot pin')
    return digest


def assess(pin,day,out,finals):
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        digest=fetch(pin,root,day)
        run(root,digest,out,capture=finals)


def rollover(today,out):
    require(now().astimezone(live.PT).date().isoformat()==today,'current Pacific date required')
    day=(date.fromisoformat(today)-timedelta(days=1)).isoformat()
    pin=primary(day)
    out.mkdir(parents=True,exist_ok=False)
    source.record(out/'origin.json',dict(day=day,artifact=pin,**POLICY))
    launch=read(PINS.with_name('launch.json'))
    if day==launch['day']:
        # Keep the PR pilot outside the main sample even if both ran that day.
        assess(launch,day,out/'launch_only',True)
    if pin is None:
        print(day,'NO_PRIOR_FREEZE')
        return
    assess(pin,day,out/'graded',True)
    if day=='2026-12-21':
        for cohort,receipt in read(PINS).items():
            if cohort in ('college_supplement','separate_prior'):
                assess(receipt,day,out/cohort,True)


if __name__=='__main__':
    rollover(sys.argv[1],Path(sys.argv[2]))
