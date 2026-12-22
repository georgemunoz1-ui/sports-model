"""One prospective research-only mixed visitor cohort. Never extends D1 eligibility."""
from pathlib import Path
import os
from math import fsum
from research.shadow_council.freeze import (CLOCK, POLICY, archived, history, source,
                                        read, live, compare, now, require, identity)
from research.shadow_council.hosted import download
from .mixed import MIXED, forecast
DAY='2026-12-22'
PIN=dict(id=17573313695,digest='sha256:f59c79c17bb9e0f2596bf1ca10297054f6904ab705dac0f9e246f8ab92679076')
require(now().astimezone(live.PT).date().isoformat()==DAY,'current-day only')
download(PIN,Path('parent'))
root=Path('parent/fresh')
card=read(root/'card.json')
require(card['day']==DAY and card['authority'] is False and card['run']=='51120329086'
        and card['revision']=='76da603c99ab5f76edff5be79d2a4143084f5842','parent')
out=Path('mixed')
slate=card['games']
built=CLOCK(card['built'])
h,members,proof=history(root,'CBB',{g['id'] for g in slate},built,slate)
rows=[]
for g in slate:
    if g['league']!='CBB' or g['aid'] in members: continue
    x=dict(**identity(g),laws={})
    rows.append(x)
    if now()>=CLOCK(g['start']):
        x['hold']='START_PASSED'
        continue
    law,trace=forecast(root,h,members,g,proof,now().isoformat())
    require(g['meta']['pooled_sides']==['away'] and g['meta']['history_sha256']==proof['sha256']
            and g['meta']['model']==source.VERSION,'reference')
    x['laws']={MIXED:law,'reference':archived(root,g,built)}
    x['trace']=trace
    x['ref_meta']=g['meta']
    x['centers']={arm:[fsum(t[i]*t[2] for t in pairs) for i in [0,1]]
                  for arm,pairs in x['laws'].items()}
require(len(rows)==11,'census')
meta=dict(**POLICY,day=DAY,run=os.environ['GITHUB_RUN_ID'],attempt=os.environ['GITHUB_RUN_ATTEMPT'],
          sha=os.environ['GITHUB_SHA'],parent=PIN,model=MIXED,history=proof,
          code={f.name:source.sha(f.read_bytes()) for f in Path(__file__).parent.glob('*.py')})
source.record(out/'laws.json',dict(**meta,rows=rows))
frozen=now()
fresh={g['id']:g for g in live.capture(DAY,out/'snapshot')}
for r in rows:
    if 'hold' in r: continue
    g=fresh.get(r['id'])
    if not g or identity(g)!=identity(r) or not frozen<=CLOCK(g['captured'])<CLOCK(g['start']):
        r['hold']='IDENTITY_OR_CLOCK'
        continue
    r.update(quote=g['quote'],captured=g['captured'],source=g['source'],cells=compare(r,g['quote']))
    assert 'incumbent' not in r['cells']['ML']['arms']
issued=now()
for r in rows:
    if issued>=CLOCK(r['start']):
        r.pop('cells',None)
        r['hold']='START_PASSED'
source.record(out/'issued.json',dict(**meta,rows=rows,frozen=frozen.isoformat(),
              issued=issued.isoformat(),law_sha256=source.sha((out/'laws.json').read_bytes())))
print('Hosted visitor diagnostic',len(rows),'pregame',sum('cells' in r for r in rows))
