"""Pair the initial daily quote snapshot with already-frozen distributions.

This comparison has its own issue clock. A scenario is never a quoted line.
"""
from datetime import date
from math import fsum
import gzip
import os
from pathlib import Path
from research.shadow_council.freeze import CLOCK,POLICY,source,read,live,compare,now,require,identity,LAB
from research.shadow_council.hosted import download
from research.shadow_council.grade import verify,equivalent,events
from scripts.slate_verify import verify as verify_initial

DAY='2026-12-22'
PINS={'initial':dict(id=17576762027,digest='sha256:3f987c77b985dcfd90ac78f0834c35659d19de91260c08a7082c7077d8083da9'),
      'pilot':dict(id=17573985831,digest='sha256:e1315df555839ac73d5dd89673430d672d42fa86bbdc104b3acf1a7ec1b1905a'),
      'visitor':dict(id=17575707540,digest='sha256:8f75cf8f46823613b8dec9b8d1fe4463c81c16f42e1e480ebd6b28df0e894764')}
for k,v in PINS.items():
    download(v,Path(k))
start=now()
require(start.astimezone(live.PT).date().isoformat()==DAY,'today only')
f=verify(Path('pilot'),'b5579c9f37416c4b86280f072521023039c71e93ad1c1205a00521ab071d4544')
laws={g['id']:g for g in read(Path('pilot/laws.json'))['rows']}
m=read(Path('visitor/issued.json'))
require(m['run']=='51127490964' and m['automatic_promotion'] is False
        and source.sha(Path('visitor/laws.json').read_bytes())==m['law_sha256'],'visitor binding')
mixed={g['id']:g for g in m['rows']}
daily=Path('initial')
report,_=verify_initial(daily)
require(report==read(daily/'readback.json') and str(report['run'])=='51127132634','daily readback')
card=read(daily/'card.json')
require(card['day']==DAY and card['authority'] is False,'source')
supp={g['id']:g for g in read(daily/'supplement.json')['rows'] if g.get('quote')}
espn={}
for src,e in events(daily,DAY):
    x=live.extract(e,src,date.fromisoformat(DAY))
    if x and 'excluded' not in x:
        espn[x['source'],x['id']]=x
rows=[]
for g in card['games']:
    if g['league'] in ('FBS','FCS'):continue
    k=g['id']
    x=espn[g['source'],k]
    require(identity(g)==identity(x)==identity(laws[k]), 'event')
    q=g['quote']
    if 'quote_source' in g:
        extra=supp[k]
        require(extra['file']==g['quote_source'] and extra['quote']==q and
                source.sha(gzip.decompress((daily/extra['file']).read_bytes()))==extra['sha256_raw'],'supplement')
    else:
        require(x['quote']==q,'source quote')
    if k in mixed:
        saved=mixed[k]
        arm=m['model']
        require('cells' in saved and identity(saved)==identity(g) and not q
                and equivalent(compare(saved,saved['quote']),saved['cells']),'mixed evidence')
        t=m['issued']
        threshold=dict(home_line=g['line'],total=g['total'])
    else:
        saved=laws[k]
        arm=LAB
        t=f['issued']
        require(CLOCK(t)<=CLOCK(q['captured'])<CLOCK(g['start']),'quote clock')
        threshold=q
    require(CLOCK(t)<start<CLOCK(g['start']),'pregame only')
    cells=compare(saved,threshold)
    require(all(arm in c['arms'] for c in cells.values()),'missing challenger')
    for market,c in cells.items():
        c['scenario']=bool(k in mixed and market!='ML')
        if c['scenario']:require(c['market'] is None,'scenario pricing')
    centers={a:[fsum(t[i]*t[2] for t in v) for i in (0,1)] for a,v in saved['laws'].items()}
    rows.append(dict(**identity(g),cells=cells,arm=arm,centers=centers,quote=q,
                    model_issued=t,source=g.get('quote_source',g['source'])))
issued=now()
require(len(rows)==97 and len({g['id'] for g in rows})==97 and
        all(issued<CLOCK(g['start']) for g in rows),'census or clock')
source.record(Path('out/lines.json'),dict(**POLICY,day=DAY,pins=PINS,run=os.environ['GITHUB_RUN_ID'],
              revision=os.environ['GITHUB_SHA'],issued=issued.isoformat(),rows=rows,initial=report))
print('pregame',len(rows),'matched prices',sum(bool(c['market']) for g in rows for c in g['cells'].values()))
