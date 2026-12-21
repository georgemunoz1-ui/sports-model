"""Offline agent guide. Reads tracked source text, never imports a model or runs a workflow."""
import argparse
import ast
import json
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 'docs/feature-map'
TRACKS = 'NFL FBS FCS CBB NBA WNBA MLB NHL MLS'.split()
MARKETS = 'ML ATS TOTAL PROP SEASON'.split()
REGISTRY = 'data/model_selection/defaults_v1.json'


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT).decode()


def read(path):
    return json.loads((ROOT/path).read_text(encoding='utf8'))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


@lru_cache(None)
def tree(path):
    return ast.parse((ROOT/path).read_bytes(), filename=path)


def constant(path, name):
    node, = [x for x in tree(path).body if isinstance(x, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == name for t in x.targets)]
    return ast.literal_eval(node.value)


def func(path, name):
    node, = [x for x in tree(path).body if isinstance(x, ast.FunctionDef) and x.name == name]
    return node


def dict_keys(node, prefix=''):
    for key, value in zip(node.keys, node.values):
        label = prefix + ast.literal_eval(key)
        if isinstance(value, ast.Dict):
            yield from dict_keys(value, label+'.')
        else:
            yield label


def groups():
    """Specific source contracts only. No execution of model code or arbitrary expressions."""
    out = []

    def add(routes, label, source, fields, role='predictor', tracks=None):
        fields = list(fields)
        require(fields and len(fields) == len(set(fields)) and
                all(isinstance(x,str) and x for x in fields), label)
        out.append(dict(routes=routes.split(), label=label, source=source, role=role,
                        tracks=tracks.split() if tracks else [], names=fields))

    base = 'models/nfl/contextual/base_features.py'
    ctx = 'models/nfl/contextual/features.py'
    nba = 'models/experiments/nba_efficiency.py'
    cfb = 'models/experiments/cfb_efficiency.py'
    mc = 'models/nba/efficiency_monte_carlo_shadow_v1_1.py'
    for routes,label,path,key,role in [
        ('nfl-base nfl-qb nfl-context','NFL team, weather and venue',base,'MODEL_FEATURES','predictor'),
        ('nfl-qb nfl-context','Quarterback',ctx,'QB_FEATURES','predictor'),
        ('nfl-context','Travel and body clock',ctx,'TRAVEL_FEATURES','predictor'),
        ('nfl-live','Live football state','models/nfl/modes/core.py','LIVE_FEATURES','live'),
        ('cfb-eff','College efficiency control',cfb,'BASELINE_FEATURES','predictor'),
        ('nba nhl mls physical-rest','Score history and rest','models/current/baseline.py','FEATURES','predictor'),
        ('availability','Availability fit','models/current/availability.py','FEATURES','predictor'),
        ('wnba','WNBA regular season','harness/wnba_model_v1.py','FEATS','predictor'),
        ('nba-eff','NBA personnel',nba,'PERSONNEL_FEATURES','predictor'),
        ('nba-eff','NBA possession pace',nba,'PACE_FEATURES','predictor'),
        ('nba-eff','NBA matchup efficiency',nba,'EFF_FEATURES','predictor'),
        ('nba-eff','NBA simulation snapshot',mc,'REQUIRED_SNAPSHOT','input'),
        ('nba-eff','NBA simulation parameters',mc,'REQUIRED_PARAMETERS','parameter')]:
        add(routes,label,path,constant(path,key),role)

    # Expand the declared side and position comprehensions using their literal domains.
    def expand(path, name, domains):
        assign, = [n for n in tree(path).body if isinstance(n,ast.Assign)
                   and getattr(n.targets[0],'id',None)==name]
        comp, = [x for x in ast.walk(assign) if isinstance(x,(ast.ListComp,ast.GeneratorExp))]
        import itertools
        axes = []
        for g in comp.generators:
            require(not g.ifs and isinstance(g.target,ast.Name),name)
            values = domains[g.iter.id] if isinstance(g.iter,ast.Name) else ast.literal_eval(g.iter)
            axes.append([(g.target.id,v) for v in values])
        require(isinstance(comp.elt,ast.JoinedStr),name)
        result = [''.join(t.value if isinstance(t,ast.Constant) else dict(row)[t.value.id]
                          for t in comp.elt.values) for row in itertools.product(*axes)]
        if isinstance(assign.value, ast.BinOp):
            require(isinstance(assign.value.op,ast.Add),name)
            result.extend(ast.literal_eval(assign.value.right))
        return result

    add('nfl-context','Position availability and missingness',ctx,
        expand(ctx,'AVAIL_FEATURES',{'GROUPS':constant(ctx,'GROUPS')}))
    add('cfb-eff','Pass and rush efficiency',cfb,
        expand(cfb,'EFFICIENCY_FEATURES',{'METRICS':constant(cfb,'METRICS')}))
    add('cfb-eff','College personnel',cfb,expand(cfb,'PERSONNEL_FEATURES',{}))
    add('nba-eff','Team rates and sample sizes',nba,
        expand(nba,'FEATURE_NAMES',{'RATE_NAMES':constant(nba,'RATE_NAMES')}))
    path='models/current/cfb.py'
    add('cfb','Selected FBS vector',path,dict_keys(func(path,'feature_row').body[-1].value))

    def reads(path,fn,keys):
        return sorted({node.slice.value for node in ast.walk(func(path,fn))
                       if isinstance(node,ast.Subscript) and isinstance(node.slice,ast.Constant)
                       and isinstance(node.slice.value,str) and getattr(node.value,'id',None) in keys})

    path='pipelines/cards/cbb_pace_scoring.py'
    add('cbb-pace','College basketball pace and strength',path,reads(path,'center',{'record'}),'input')
    path='pipelines/cards/live_forecast.py'
    add('live-basketball','Basketball game state',path,
        set_sorted(reads(path,'state_key',{'s'})+['away_score','home_score','home_team_fouls','away_team_fouls']),'live')
    path='models/current/mlb.py'
    inputs, = [x.value for x in func(path,'forecast').body if isinstance(x,ast.Assign)
               and getattr(x.targets[0],'id',None)=='inputs']
    add('mlb','V13 run inputs and lineage',path,dict_keys(inputs),'input')
    path='harness/run_v13_historical.py'
    add('mlb','Starting pitcher state',path,[side+'.'+key for side in ('sp_a','sp_h')
        for key in reads(path,'v13_sim',{side})],'input')
    add('mlb','Run environment',path,[a.arg for a in func(path,'v13_sim').args.args[2:7]],'input')
    path='models/wnba/efficiency_monte_carlo_v1_1.py'
    req, = [x.value for x in func(path,'run').body if isinstance(x,ast.Assign)
            and getattr(x.targets[0],'id',None)=='req']
    add('wnba-pace','WNBA required snapshot',path,ast.literal_eval(req),'input')
    add('wnba-pace','WNBA optional scenarios',path,['home_availability_per100','away_availability_per100'],'scenario')
    family={'sports':'NFL FBS FCS NBA WNBA MLB NHL MLS','football':'NFL FBS FCS',
            'basketball':'NBA WNBA','hockey':'NHL','soccer':'MLS','mlb':'MLB'}
    for name,tracks in family.items():
        path=f'research/news_information/taxonomies/{name}_event_taxonomy.v1.json'
        add('news',name.title()+' events',path,read(path)['event_types'],'fact',tracks)
        if name!='sports':
            path='research/news_information/league_transforms.py'
            add('news',name.title()+' information state',path,
                dict_keys(func(path,'_'+name).body[-1].value),'observation',tracks)
    add('quotes contracts','Observed offer','scripts/slate_sources.py',
        'book captured home_ml away_ml home_line home_ats away_ats total over under'.split(),'benchmark')
    add('card admission','Shared card identity','scripts/generate_card_force.py',
        'event_id start_time_utc model_id input_snapshot_hash model_state_config_hash forecast_status'.split(),'evidence')
    return out


def set_sorted(items):
    return sorted(set(items))


def included(r,tracks,market):
    return (not tracks or '*' in r['tracks'] or tracks.intersection(r['tracks'])) and (
        not market or '*' in r['markets'] or market in r['markets'])


def validate(routes, fields, reviews, tracked):
    ids = {r['id'] for r in routes}
    require(len(ids)==len(routes),'duplicate route')
    covered=set()
    for r in routes:
        require(all(r.get(k) for k in ('id','title','inputs','outputs','guard','kind','section','sources','tests')),
                'incomplete '+r['id'])
        for key, allowed in [('tracks',TRACKS),('markets',MARKETS)]:
            require(r[key]==['*'] or (r[key] and set(r[key])<=set(allowed)),r['id']+' '+key)
        require(set(r['related'])<=ids and r['id'] not in r['related'],'unknown or self reference '+r['id'])
        for path in files_for(r):
            require(path in tracked and (ROOT/path).is_file(),'missing '+path)
        covered.update(r['workflows'])
    workflows={p for p in tracked if re.fullmatch(r'\.github/workflows/[^/]+\.ya?ml',p)}
    require(workflows==covered,'workflow coverage '+str(sorted(workflows^covered)))
    for f in fields:
        require(f['source'] in tracked and set(f['routes'])<=ids and set(f['tracks'])<=set(TRACKS),f['label'])
    for p in reviews:
        require(re.fullmatch('[0-9a-f]{40}',p['revision']) and set(p['related'])<=ids,'review identity')
    require(set(constant('scripts/slate_sources.py','SLUGS'))==set(TRACKS),'update sport scope')
    profiles=read(REGISTRY)
    require(profiles['automatic_promotion'] is False and profiles['action_authority'] is False,
            'authority changed, review guidance')
    return len(covered)


def files_for(r):
    return r['sources']+r['tests']+r['workflows']+r.get('supporting',[])


def coverage(routes,paths):
    roots={'models','pipelines','scripts','research','sports','sportsim','harness','engine'}
    modules={p for p in paths if p.endswith('.py') and p.split('/')[0] in roots
             and '/tests/' not in p and not Path(p).name.startswith(('test_', '__init__.'))}
    linked={p for r in routes for p in r['sources']+r.get('supporting',[])}
    return dict(source_modules=len(modules), linked_modules=len(modules&linked),
                unassigned=sorted(modules-linked))


def inventory(paths,query):
    """Include every tracked path. Static symbol matches complement the curated relationships."""
    for path in sorted(paths):
        names=[]
        if path.endswith('.py'):
            try:
                names=[n.name for n in tree(path).body if isinstance(n,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))]
            except (ValueError,SyntaxError):
                names=['PARSE_UNAVAILABLE']
        if not query or query in ' '.join([path,*names]).casefold():
            yield dict(path=path,symbols=names)


def select(routes,fields,opts):
    tracks=set(['FBS','FCS'] if opts.track=='CFB' else [opts.track] if opts.track else [])
    result=[]
    for r in routes:
        if opts.id and opts.id!=r['id'] or not included(r,tracks,opts.market):
            continue
        attached=[f for f in fields if r['id'] in f['routes'] and
                  (not tracks or not f['tracks'] or tracks.intersection(f['tracks']))]
        if opts.file and opts.file not in files_for(r)+[f['source'] for f in attached]:
            continue
        text=json.dumps([r,attached],ensure_ascii=False).casefold()
        if all(word in text for word in opts.query.casefold().split()):
            result.append(dict(r,fields=attached))
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('query',nargs='?',default='',help='words or exact feature name')
    parser.add_argument('--id',help='exact route ID')
    parser.add_argument('--track',type=str.upper,choices=TRACKS+['CFB'])
    parser.add_argument('--market',type=str.upper,choices=MARKETS)
    parser.add_argument('--agent', help='planning role or council seat from handoffs.json')
    parser.add_argument('--file',help='reverse lookup of a repository-relative path')
    parser.add_argument('--json',action='store_true')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--html', type=Path, help='render a new standalone offline navigator')
    mode.add_argument('--check',action='store_true')
    mode.add_argument('--inventory',action='store_true',help='all tracked paths and top-level Python symbols')
    mode.add_argument('--refresh',action='store_true',help='rewrite the field index from declared inputs')
    o=parser.parse_args()
    paths=set(git('ls-files','-z').strip('\0').split('\0'))
    if o.inventory:
        if o.id or o.file or o.track or o.market or o.agent:
            parser.error('inventory supports query and --json only')
        items=list(inventory(paths,o.query.casefold()))
        print(json.dumps(items) if o.json else '\n'.join(i['path'] for i in items))
        return 0 if items else 1
    routes=read(DOC/'routes.json')
    reviews=read(DOC/'reviews.json')
    fields=groups()
    handoffs=read(DOC/'handoffs.json')
    plan=read('docs/research/V3_EXECUTION_PLAN_20261211.json')
    expected={a['id'] for a in plan['agents']} | set(constant('research/council/council.py','ROLES'))
    require(len(handoffs)==len(expected) and {a['id'] for a in handoffs}==expected, 'role drift')
    for a in handoffs:
        require(set(a['routes'])<={r['id'] for r in routes} and a['return'], 'handoff '+a['id'])
    count=validate(routes,fields,reviews,paths)
    snapshot=DOC/'fields.json'
    if o.refresh:
        snapshot.write_text(json.dumps(fields,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    require(fields==read(snapshot),'field drift, review and run --refresh')
    if o.check or o.refresh:
        print(json.dumps(dict(routes=len(routes),field_groups=len(fields),field_entries=sum(len(f['names']) for f in fields),
                              workflows=count,review_snapshots=len(reviews),paths=len(paths),**coverage(routes,paths))))
        return 0
    if o.html:
        payload=dict(revision=git('rev-parse','HEAD').strip(),routes=routes,groups=fields,
                     tracks=TRACKS,markets=MARKETS,handoffs=handoffs,reviews=reviews,
                     workflowCount=count,profiles=read(REGISTRY)['profiles'])
        script=json.dumps(payload,ensure_ascii=True).replace('<',r'\u003c')
        template=(DOC/'navigator.html.in').read_text(encoding='utf8')
        require(template.count('__PAYLOAD__')==1,'HTML data slot')
        with o.html.open('x',encoding='utf8') as dest:
            dest.write(template.replace('__PAYLOAD__',script))
        return 0
    if o.agent:
        agent=next((a for a in handoffs if a['id'].lower()==o.agent.lower()),None)
        if not agent:
            parser.error('Unknown role. Use '+', '.join(a['id'] for a in handoffs))
        lookup={r['id']:r for r in routes}
        routes=[lookup[i] for i in agent['routes']]
        handoffs=[agent]
    rows=select(routes,fields,o)
    ids={r['id'] for r in rows}
    refs=[p for p in reviews if ids.intersection(p['related']) or
          (o.query and not (o.agent or o.track or o.market or o.id or o.file)
           and o.query.casefold() in (p['title']+' '+p['scope']+' #'+str(p['number'])).casefold())]
    owners=[a for a in handoffs if ids.intersection(a['routes'])]
    profiles=read(REGISTRY)['profiles']
    if o.json:
        print(json.dumps(dict(schema='agent.feature_map.v1',checkout=git('rev-parse','HEAD').strip(),
            scope='SOURCE_ONLY',routes=rows,handoffs=owners,review_snapshots=refs,registry_profiles=profiles,
            automatic_promotion=False,action_authority=False),indent=2))
    else:
        if o.agent:
            print(agent['title'],'→',agent['return'])
        for r in rows:
            print(f"{r['id']}  {r['title']}  [{r['kind']}]")
            print('  ',r['inputs'],'→',r['outputs'])
            print('  ',r['guard'])
            print('   Inspect',*r['sources'])
            if r.get('supporting'):
                print('   Related files including historical code',*r['supporting'])
            print('   Tests',*r['tests'])
            if r['workflows']: print('   Workflows',*r['workflows'])
            if r['related']: print('   Related',*r['related'])
            for f in r['fields']:
                print('  ',f['label'],'·',f['role'],'·',f['source'],'→',', '.join(f['names']))
        if refs:
            for p in refs:
                print('Review snapshot #'+str(p['number']),p['scope'])
        if not rows and refs:
            print('Review work only. No corresponding source route found.')
        if not rows and not refs:
            print('No curated match. Search paths and symbols with --inventory.',file=sys.stderr)
    return 0 if rows or refs else 1


if __name__=='__main__':
    sys.exit(main())
