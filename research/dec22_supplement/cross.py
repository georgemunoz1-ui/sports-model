"""Compare retained Lab and authorized CBB pairs at a fresh pre-start quote only."""
from pathlib import Path
from math import fsum
from zoneinfo import ZoneInfo
import os, re, gzip, json
from urllib.request import urlopen
from research.shadow_council.freeze import (CLOCK,POLICY,source,read,live,compare,now,
        require,identity,LAB,distribution,native)
from research.shadow_council.hosted import download
from research.shadow_council.grade import verify
from scripts import slate_native,slate_supplement

DAY='2026-12-22'
PARENT=dict(run='51127132634',attempt='1',revision='b445877f138d2979089eb8f235f14e43350f5cfd')
PINS={'evidence-cbb-2026-12-22-51127132634-1':dict(id=17576636769,digest='sha256:de17d5c504b9d5d31e70a55848ac31ed6c906b17387d271a3ba33ae1c6618f0f'),
      'pilot':dict(id=17573985831,digest='sha256:e1315df555839ac73d5dd89673430d672d42fa86bbdc104b3acf1a7ec1b1905a')}
require(now().astimezone(live.PT).date().isoformat()==DAY,'today')
for k,v in PINS.items(): download(v,Path(k))
f=verify(Path('pilot'),'b5579c9f37416c4b86280f072521023039c71e93ad1c1205a00521ab071d4544')
r,c,load,proof=native.parent_stage(Path('.'),DAY,'cbb',PARENT)
v=json.loads(load('verification.json'))
require(v['status']=='PASS' and v['card_sha256']==r['card_sha256'] and
        v['forecasts_replayed']==len(r['verified_event_ids'])==71,'native verification')
out=Path('cross')
rows=[]
for item in read(Path('pilot/laws.json'))['rows']:
    if LAB not in item['laws'] or item['league']!='CBB' or 'CBB:'+item['id'] not in r['verified_event_ids']:
        continue
    require('incumbent' not in item['laws'],'no replacement')
    fg=slate_native.forecast(item,r,c)
    x,y,s=slate_native.cbb(item,fg,load)
    require(int(x.min())>=0 and int(y.min())>=0,'scores')
    item['laws']['incumbent']=distribution(x,y,[1]*len(x),'CBB')
    item['native_control']=dict(model=fg['model_id'],generated=c['generated_at_utc'],id=fg['event_id'],draws=s)
    rows.append(item)
require(len(rows)==71,'lost verified CBB control')
meta=dict(**POLICY,day=DAY,pins=PINS,run=os.environ['GITHUB_RUN_ID'],revision=os.environ['GITHUB_SHA'],
          producer=PARENT,native=proof,verified=v,lab_issued=f['issued'],native_issued=c['generated_at_utc'])
source.record(out/'laws.json',dict(**meta,rows=rows))
frozen=now()
snap=out/'snapshot'
games=live.capture(DAY,snap)
byid={g['id']:g for g in games}
try:
    extra={g['id']:g for g in slate_supplement.recover(DAY,snap,games) if g.get('quote')}
except Exception as exc:
    extra={}
    source.record(out/'extra-error.json',dict(problem=str(exc)))

def alternate():
    """Separate board-level observation for incomplete ML only. Never mix prices."""
    from bs4 import BeautifulSoup
    url='https://nba.statz.ai/college-basketball/odds'
    with urlopen(url,timeout=12) as resp:
        raw=resp.read()
    at=now().isoformat()
    path='statz.html.gz'
    (snap/path).write_bytes(gzip.compress(raw,mtime=0))
    doc=BeautifulSoup(raw,'html.parser')
    text=' '.join(doc.stripped_strings)
    stamp=re.search(r'Updated Dec 22 at [0-9:]+ [AP]M ET',text)
    require('Tuesday, December 22' in text and stamp,'not current board')
    book=dict(url=url,file=path,captured=at,sha256_raw=source.sha(raw),updated=stamp.group(0),pairs={})
    for g in games:
        if g['league']!='CBB' or g['id'] not in ('401916323','401916295','401920208','401909511','401920804'):continue
        tip=CLOCK(g['start']).astimezone(ZoneInfo('America/New_York')).strftime('%-I:%M %p ET')
        for h in doc.find_all('h2'):
            label=' '.join(h.stripped_strings)
            if ' at ' not in label:continue
            a,b=[re.sub('^[0-9]+ ','',x).strip() for x in label.split(' at ',1)]
            if not (g['away'].startswith(a+' ') and g['home'].startswith(b+' ')):continue
            table=h.find_next('table')
            if not table or table.find_previous('h2')!=h: continue
            context=' '.join(text.split(label)[-1].split('Book ')[0].split())
            if tip not in context:continue
            headers=[' '.join(x.stripped_strings) for x in table.select('th')]
            if headers[3:5]!=[g['aabbr']+' ML',g['habbr']+' ML']:continue
            for tr in table.select('tr'):
                vals=[' '.join(x.stripped_strings).replace('−','-') for x in tr.select('td')]
                if len(vals)!=8 or vals[0]!='Fanatics':continue
                if not all(re.fullmatch('[+-][0-9]+',n) and abs(int(n))>=100 for n in vals[3:5]):continue
                book['pairs'][g['id']]=dict(book='Fanatics via Statz',away_ml=int(vals[3]),home_ml=int(vals[4]),
                                         captured=at,board_updated=book['updated'],label=label,tip=tip)
    source.record(snap/'secondary.json',book)
    return book['pairs']
try: alt=alternate()
except Exception as e:
    alt={}
    source.record(out/'secondary-error.json',dict(problem=str(e)))
results=[]
for item in rows:
    k=item['id']
    g=byid.get(k)
    result=identity(item)
    results.append(result)
    if not g or identity(g)!=identity(item) or now()>=CLOCK(item['start']):
        result['hold']='POST_START_OR_IDENTITY'
        continue
    q=extra[k]['quote'] if k in extra else g['quote']
    require(frozen<=CLOCK(g['captured'])<CLOCK(g['start']) and
            (not q or frozen<=CLOCK(q['captured'])<CLOCK(g['start'])),'quote timing')
    cells=compare(item,q)
    centers={a:[fsum(t[i]*t[2] for t in v) for i in (0,1)] for a,v in item['laws'].items()}
    result.update(quote=q,cells=cells,centers=centers,source=extra[k]['file'] if k in extra else g['source'])
    if k in alt and not cells['ML'].get('market') and frozen<=CLOCK(alt[k]['captured'])<CLOCK(g['start']):
        result['secondary_ml']=dict(quote=alt[k],cell=compare(item,alt[k])['ML'])
issued=now()
for g in results:
    if issued>=CLOCK(g['start']):
        g.pop('cells',None)
        g.pop('secondary_ml',None)
        g['hold']='POST_START'
source.record(out/'matches.json',dict(**meta,rows=results,frozen=frozen.isoformat(),
    issued=issued.isoformat(),law_sha256=source.sha((out/'laws.json').read_bytes())))
print('pregame',sum('cells' in g for g in results),'alternate',len(alt),
      'paired',sum(bool(v.get('market')) for g in results for v in g.get('cells',{}).values()))
