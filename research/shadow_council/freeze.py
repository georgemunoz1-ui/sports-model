"""Hosted card -> independent score laws -> new quote snapshot -> immutable research cells."""
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import sys

import numpy as np
from scripts import slate_draws as source, slate_sources as live
from . import native, lab_bridge
from .lab_bridge import LAB, POOL, team
from .independent import PRIOR, inputs, prior_model
from .models import challengers, distribution, settle, require, TRACKS, FORM, ANALOG

POLICY = dict(automatic_promotion=False, market_overlay=False, action_authority=False,
              publication=False, qualification='NO_PICK', release='RED_HOLD', units=0)
MARKETS = ('ML','ATS','OU')
CLOCK = live.instant


def now():
    return datetime.now(timezone.utc)


def read(p):
    return json.loads(p.read_bytes())


def bind_season(league, slate, season, sources):
    games=[g for g in slate if g['league']==league]
    require(games and all(source.season_for(league,g['start'])==season for g in games),
            'wrong history season')
    return {str(g[key]) for g in games for key in ('hid','aid')} - set(sources)


def history(root, league, excluded, built, slate):
    record = read(root/'paired'/f'{league}.json')
    payload = record['accepted']
    cutoff = CLOCK(record['cutoff'])
    require(cutoff<=built and payload['league']==league and
            source.sha(source.packed(payload))==record['sha256'], 'history binding')
    actual = {}
    failures = sorted(bind_season(league,slate,payload['season'],record['sources']))
    for team, receipt in record['sources'].items():
        if 'failed' in receipt:
            failures.append(team)
            continue
        require(team.isdecimal(), 'team ID')
        raw = gzip.decompress((root/'history'/league/f'{team}.json.gz').read_bytes())
        require(source.sha(raw)==receipt['sha256'], 'history hash')
        obj = json.loads(raw)
        require(str(obj['team']['id'])==team and int(obj['season']['year'])==payload['season'], 'team season')
        for k,row in source.clean(obj,receipt,payload['season'],excluded,cutoff).items():
            require(actual.setdefault(k,row)==row, 'conflicting finals')
    require(source.packed(actual)==source.packed(payload['history']), 'history replay mismatch')
    return actual, set(payload['teams']), dict(sha256=record['sha256'], cutoff=record['cutoff'],
        failed_teams=failures, season=payload['season'], finals=len(actual))


def archived(root,g,built):
    meta = g['meta']
    raw = root/meta['draws']
    require(raw.resolve().is_relative_to(root.resolve()) and
            source.sha(raw.read_bytes())==meta['sha256'] and CLOCK(meta['created'])<=built,
            'archived pairs')
    with np.load(raw,allow_pickle=False) as z:
        pairs = np.stack([z['home'],z['away']],axis=1)
    require(pairs.shape==(g['n'],2) and len(pairs)>0 and np.isfinite(pairs).all()
            and (pairs>=0).all() and (pairs.astype(int)==pairs).all(),'score data')
    unique, counts = np.unique(pairs,axis=0,return_counts=True)
    return distribution(*unique.T,counts,g['league'])


def identity(g):
    return {k:g[k] for k in ('id','league','home','away','hid','aid','neutral','start')}


def prepare(root,card,out,stages,parent=None):
    cache = {}
    built = CLOCK(card['built'])
    require(card['authority'] is False and built<=now(), 'invalid card')
    slate = read(root/'slate.json')
    require([identity(g) for g in slate]==[identity(g) for g in card['games']], 'identity drift')
    excluded = {g['id'] for g in slate}
    require(len(excluded)==len(slate), 'duplicate fixture')
    qb = read(root/'native-ml.json') if (root/'native-ml.json').exists() else {}
    histories, errors, provenance, rows = {}, {}, {}, []
    for league in sorted({g['league'] for g in slate}):
        require(league in TRACKS,'unknown league')
        try:
            if league in ('FBS','FCS'):
                from .college import history as offline
                h, members, provenance[league] = offline(stages,card,league,excluded,built,parent)
            else:
                h, members, provenance[league] = history(root,league,excluded,built,slate)
            group = [g for g in slate if g['league']==league and CLOCK(g['start'])>now()]
            prior = {}
            if group and league not in ('FBS','FCS'):
                try:
                    expanded = h.copy()
                    prior = inputs(out,league,group,expanded,members,provenance[league],excluded)
                    h = expanded
                except (OSError,KeyError,TypeError,ValueError) as exc:
                    provenance[league]['extension_failure']=str(exc)
            histories[league] = h,members,prior
        except (OSError,KeyError,TypeError,ValueError) as e:
            errors[league]=str(e)
    for g in card['games']:
        key, lg = g['id'],g['league']
        row = dict(**identity(g), context=g.get('context'), laws={}, issues=[])
        rows.append(row)
        if g.get('archive') or now()>=CLOCK(g['start']):
            row['issues'].append('START_PASSED')
            continue
        if lg in errors:
            row['issues'].append('HISTORY: '+errors[lg])
        else:
            h,members,prior = histories[lg]
            try:
                require(lg!='CBB' or {g['hid'],g['aid']}<=members,'outside verified D1 team list')
                require('prior' in provenance[lg], 'unverified prior season')
                require(not provenance[lg]['prior']['missing_windows'],'missing prior windows')
                row['laws'][PRIOR]=prior_model(prior,g['hid'],g['aid'],g['neutral'],lg)
            except (KeyError,ValueError,ArithmeticError) as e:
                row['issues'].append('PRIOR: '+str(e))
            try:
                require(lg!='CBB' or {g['hid'],g['aid']}<=members,'outside verified D1 team list')
                require(not {g['hid'],g['aid']}.intersection(provenance[lg]['failed_teams']), 'missing team history')
                row['laws'].update(challengers(h,g['hid'],g['aid'],g['neutral'],lg,row['issues']))
            except (ValueError,ArithmeticError) as e:
                row['issues'].append('CHALLENGERS: '+str(e))
            try:
                require(lg!='CBB' or {g['hid'],g['aid']}<=members,'outside verified D1 team list')
                require(not {g['hid'],g['aid']}.intersection(provenance[lg]['failed_teams']), 'missing team history')
                row['laws'][LAB], row['team_fit'] = lab_bridge.law(
                    h,g,provenance[lg]['cutoff'],now().isoformat())
            except (KeyError,ValueError,TypeError,ArithmeticError) as exc:
                row['issues'].append('LAB: '+str(exc))
        if g.get('kind') in ('Native pairs','History simulation'):
            label = 'incumbent' if g['kind']=='Native pairs' else 'reference'
            require((g['meta']['model']==source.VERSION)==(label=='reference'), 'reference mislabeled')
            row['laws'][label] = archived(root,g,built)
            row[label] = {k:g['meta'].get(k) for k in ('model','created','sha256','seed','pooled')}
        if stages and lg not in ('CBB','NFL','FBS','FCS') and 'incumbent' not in row['laws']:
            native.attach(stages,card['day'],g,row,cache,parent)
        if lg=='NFL' and key in qb:
            m = qb[key]
            path = root/m['ml_draws']
            require(path.resolve().is_relative_to(root.resolve()) and
                    source.sha(path.read_bytes())==m['ml_sha256'] and CLOCK(m['ml_created'])<=built,
                    'QB binding')
            arr = np.load(path,allow_pickle=False)
            require(arr.shape==(m['ml_count'],) and len(arr)>0 and np.isin(arr,[0,1]).all()
                    and float(arr.mean())==m['ml_home'], 'QB distribution')
            row['qb'] = {k:m[k] for k in ('ml_model','ml_created','ml_sha256','ml_home')}
    return rows,provenance,errors


def soccer_quote(game,event):
    q=game['quote']
    for offer in event['competitions'][0].get('odds') or []:
        book=(offer.get('provider') or {}).get('name')
        if not book or (q and q['book']!=book):
            continue
        try:
            prices={side+'_ml':int(str(offer['moneyline'][side]['close']['odds']).replace('−','-'))
                    for side in ('home','away','draw')}
            if all(abs(v)>=100 for v in prices.values()):
                return {**q,'book':book,'captured':game['captured'],**prices}
        except (TypeError,KeyError,ValueError):
            continue
    return q


def contract(league,key,q):
    names = {'ML':['home_ml','away_ml'], 'ATS':['home_ats','away_ats'], 'OU':['over','under']}[key]
    if league=='MLS' and key=='ML':
        names.append('draw_ml')
    line = None if key=='ML' else q.get('home_line' if key=='ATS' else 'total')
    if key!='ML' and (line is None or line*2!=round(line*2)):
        return None
    odds = [q.get(k) for k in names]
    p = None
    if all(type(x)==int and abs(x)>=100 for x in odds):
        raw = [100/(100+x) if x>0 else -x/(100-x) for x in odds]
        p = [x/sum(raw) for x in raw]
    return dict(line=line,odds=odds,market=p)


def compare(row, quote):
    cells={}
    for key in MARKETS:
        item = contract(row['league'],key,quote)
        if item is None:
            cells[key] = dict(hold='NO_EXACT_LINE',arms={})
            continue
        arms = {}
        for name,law in row['laws'].items():
            if row['league']=='NFL' and name=='incumbent' and key=='ML':
                continue
            try:
                arms[name]=settle(law,key,item['line'],row['league'])
            except ValueError as exc:
                if str(exc)!='no decisive mass':
                    raise
                item.setdefault('arm_holds',{})[name]='ALL_PUSH'
        if key=='ML' and 'qb' in row:
            p=row['qb']['ml_home']
            arms['incumbent']=dict(p=[p,1-p],push=None)
        if key in row.get('stage_control',{}):
            require('incumbent' not in arms, 'duplicate control')
            staged=native.arm(row['stage_control'],key,item['line'])
            if staged:
                arms['incumbent']=staged
        if LAB in arms and 'incumbent' in arms:
            arms[POOL] = lab_bridge.pool(arms['incumbent'],arms[LAB])
        item.update(arms=arms, matched=bool(item['market'] and
                    {'incumbent',FORM,ANALOG}<=arms.keys()))
        cells[key]=item
    return cells


def freeze(root,out,stages=None,parent=None):
    require(not out.exists(), 'use a fresh directory')
    out.mkdir(parents=True)
    card = read(root/'card.json')
    require(card['day']==now().astimezone(live.PT).date().isoformat(), 'no backdated forecasts')
    rows,provenance,errors = prepare(root,card,out,stages,parent)
    code = {p.name:source.sha(p.read_bytes()) for p in
            [Path(__file__),Path(__file__).with_name('models.py'),Path(live.__file__),Path(source.__file__),
             Path(__file__).with_name('independent.py'),Path(native.__file__),Path(team.__file__),Path(lab_bridge.__file__),Path(__file__).with_name("college.py")]}
    source.record(out/'laws.json',dict(code=code,history=provenance,rows=rows,**POLICY))
    law_sha = source.sha((out/'laws.json').read_bytes())
    frozen = now()
    fresh = live.capture(card['day'],out/'snapshot')
    index={g['id']:g for g in fresh}
    audit = read(out/'snapshot'/'sources.json')
    results=[]
    for r in rows:
        g=index.pop(r['id'],None)
        item={k:v for k,v in r.items() if k not in ('laws','stage_control')}
        item['models']=list(r['laws'])
        if ('stage_control' in r or 'qb' in r) and 'incumbent' not in item['models']:
            item['models'].append('incumbent')
        if frozen>=CLOCK(r['start']):
            item['hold']='POST_START'
        elif not g or identity(g)!=identity(r):
            item['hold']='SCHEDULE_NOT_RECONFIRMED'
        elif CLOCK(g['captured'])>=CLOCK(g['start']):
            item['hold']='POST_START'
        else:
            q=g['quote']
            if r['league']=='MLS':
                raw=gzip.decompress((out/'snapshot'/g['source']).read_bytes())
                event,=[e for e in json.loads(raw)['events'] if str(e['id'])==r['id']]
                q=soccer_quote(g,event)
            require(frozen<=CLOCK(g['captured'])<CLOCK(g['start']), 'quote clock')
            item.update(quote=q,source=g['source'],cells=compare(r,q))
        results.append(item)
    for g in index.values():
        results.append(dict(**identity(g),models=[],hold='NEW_FIXTURE_NO_FROZEN_HISTORY'))
    issued = now()
    for r in results:
        if 'cells' in r and issued>=CLOCK(r['start']):
            del r['cells']
            r['hold']='POST_START'
    summary = {}
    for league in TRACKS:
        group = [r for r in results if r['league']==league]
        summary[league]=dict(scheduled=len(group),eligible=sum('cells' in r for r in group))
        for key in MARKETS:
            cells = [r['cells'][key] for r in group if 'cells' in r]
            summary[league][key]=dict(
                lab=sum(LAB in c['arms'] for c in cells),
                lab_market=sum(bool(LAB in c['arms'] and c.get('market')) for c in cells),
                lab_matched=sum(bool(POOL in c['arms'] and c.get('market')) for c in cells),
                prior=sum(PRIOR in c['arms'] for c in cells),
                five=sum(bool(c.get('matched') and PRIOR in c['arms']) for c in cells),
                challengers=sum({FORM,ANALOG}<=c['arms'].keys() for c in cells),
                incumbent=sum('incumbent' in c['arms'] for c in cells),
                priced=sum(bool(c.get('market')) for c in cells),
                matched=sum(bool(c.get('matched')) for c in cells))
    result=dict(schema='council.shadow.v3',lab_protocol=source.sha(Path(__file__).with_name('lab.md').read_bytes()),prior_sample='fixed_calendar.v1',extension=source.sha(Path(__file__).with_name('extension.md').read_bytes()),
        day=card['day'],run=os.getenv('GITHUB_RUN_ID'),
        attempt=os.getenv('GITHUB_RUN_ATTEMPT'),revision=os.getenv('GITHUB_SHA'),
        source_artifacts=parent,parent_run=card['run'],parent_revision=card['revision'],parent_sha256=source.sha((root/'card.json').read_bytes()),
        protocol=source.sha(Path(__file__).with_name('protocol.md').read_bytes()),
        hosted=source.sha(Path(__file__).with_name('hosted.py').read_bytes()),
        frozen=frozen.isoformat(),issued=issued.isoformat(),law_sha256=law_sha,
        original_feeds=card['feeds'],fresh_feeds=audit['complete_sources'],excluded=audit['excluded'],
        errors=errors,summary=summary,rows=results,**POLICY)
    source.record(out/'freeze.json',result)
    print(json.dumps(summary,sort_keys=True))
    print('FREEZE_SHA256',source.sha((out/'freeze.json').read_bytes()),'ISSUED',issued.isoformat(),errors)
    if any(v['ML']['challengers'] or v['ML']['prior'] or v['ML']['lab'] for v in summary.values()):
        source.record(out/'nonempty.json',dict(count=sum(v['ML']['lab'] for v in summary.values())))
    elif not audit['complete_sources'] or not card['feeds']:
        raise ValueError('no eligible challengers and incomplete acquisition')


if __name__=='__main__':
    freeze(*map(Path,sys.argv[1:]))
