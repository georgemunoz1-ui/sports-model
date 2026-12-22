"""Independent shadow job. Read only same-repository main daily artifacts.

Run the challenger even when the operational parent cannot supply native controls.
Keep the two runs' identifiers separate, including on replay.
"""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from scripts import slate_sources as live, slate_draws as source
from .freeze import now, read, require, freeze
from .grade import run


def api(route, output=None):
    cmd=['gh','api','repos/'+os.environ['GITHUB_REPOSITORY']+'/actions/'+route]
    if output:
        with output.open('xb') as fp:
            subprocess.run(cmd,stdout=fp,check=True,timeout=120)
        return
    return json.loads(subprocess.check_output(cmd,timeout=30))


def eligible(w,day):
    return (w['path']=='.github/workflows/daily-card.yml' and w['head_branch']=='main'
            and w['event'] in ('schedule','workflow_dispatch') and w['status']=='completed'
            and w['head_repository']['full_name']==w['repository']['full_name']==os.environ['GITHUB_REPOSITORY']
            and live.instant(w['created_at']).astimezone(live.PT).date().isoformat()==day)


def download(a, dest):
    with TemporaryDirectory(dir=dest.parent) as tmp:
        tmp=Path(tmp)
        path=tmp/'a.zip'
        api(f"artifacts/{a['id']}/zip",path)
        require('sha256:'+source.sha(path.read_bytes())==a['digest'],'artifact mismatch')
        folder=tmp/'decoded'
        with ZipFile(path) as z:
            names=set()
            for item in z.infolist():
                k=item.filename
                require(k not in names and (folder/k).resolve().is_relative_to(folder.resolve())
                        and (item.external_attr>>16 & 0o170000)!=0o120000,'invalid archive member')
                names.add(k)
            z.extractall(folder)
        folder.rename(dest)


def acquire(day, dest):
    dest.mkdir()
    parent=os.getenv('DAILY_RUN','')
    if parent:
        choices=[api('runs/'+str(int(parent)))]
    else:
        choices=api('workflows/daily-card.yml/runs?branch=main&per_page=30')['workflow_runs']
    choices=[w for w in choices if eligible(w,day)]
    if not choices:
        return None
    # Earliest completed attempt on this date. Never choose by result.
    w=min(choices,key=lambda x:(x['created_at'],x['id']))
    rid,attempt=str(w['id']),str(w['run_attempt'])
    suffix=f'-{rid}-{attempt}'
    accepted={'slate-refresh'+suffix}
    accepted.update('evidence-'+s+'-'+day+suffix for s in
                    ('raw-recovery','nhl','nba','wnba','mlb','mls','cfb'))
    record=dict(run=rid,attempt=attempt,revision=w['head_sha'],day=day,artifacts={},errors={})
    items=api(f'runs/{rid}/artifacts?per_page=100')
    require(items['total_count']==len(items['artifacts']),'incomplete source inventory')
    for a in items['artifacts']:
        name=a['name']
        if name not in accepted:
            continue
        require(name not in record['artifacts'] and str(a['workflow_run']['id'])==rid
                and a['workflow_run']['head_sha']==w['head_sha'],'source binding')
        try:
            download(a,dest/name)
        except (OSError, subprocess.SubprocessError) as exc:
            record['errors'][name]=type(exc).__name__
            continue
        record['artifacts'][name]=dict(id=a['id'],digest=a['digest'])
    return record


def launch():
    day=now().astimezone(live.PT).date().isoformat()
    stages=Path('stages')
    try:
        parent=acquire(day, stages)
    except subprocess.SubprocessError as exc:
        print('Parent lookup unavailable:',type(exc).__name__)
        parent=None
    source.record(Path('bindings.json'),dict(day=day,parent=parent))
    root=None
    if parent:
        folder=stages/('slate-refresh-'+parent['run']+'-'+parent['attempt'])
        if (folder/'card.json').exists():
            card=read(folder/'card.json')
            require(all(card[k]==parent[k] for k in ('run','revision','day')), 'parent drift')
            # Recompute the retained paired-score displays, identities and hashes.
            # A missing control cannot turn a historical pair into an incumbent.
            from scripts.slate_verify import verify
            try:
                verification,_=verify(folder)
                source.record(Path('parent-readback.json'),verification)
                root=folder
            except (AssertionError, OSError, KeyError, TypeError, ValueError) as exc:
                parent['errors'][folder.name]='Parent verification failed: '+type(exc).__name__
                print(parent['errors'][folder.name])
    if root is None:
        # This independent history simulation has no incumbent authority.
        root=Path('fresh')
        games=live.capture(day,root)
        pairs=source.generate(games,root)
        for g in games:
            if g['id'] in pairs:
                meta=pairs[g['id']]
                g.update(kind='History simulation',meta=meta,n=meta['n'])
        source.record(root/'card.json',dict(day=day,built=now().isoformat(),games=games,
                      run=os.environ['GITHUB_RUN_ID'],revision=os.environ['GITHUB_SHA'],
                      feeds=read(root/'sources.json')['complete_sources'],authority=False))
    out=Path('shadow')
    freeze(root,out,stages if parent else None,parent=parent)
    run(out,source.sha((out/'freeze.json').read_bytes()),out/'pregame')
    source.record(out/'parent.json',dict(day=day,parent=parent))
    source.record(out/'input-card.json',read(root/'card.json'))


if __name__=='__main__':
    launch()
