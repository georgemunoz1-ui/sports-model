"""Optional CBB recovery, same-book complete pairs with location, teams and time matched."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip, json, hashlib, html, re, math
from pathlib import Path
from urllib.request import urlopen

def strip(s):
    return ' '.join(html.unescape(re.sub('<[^>]*>',' ',s)).split())

def slug(team):
    return re.sub('[^a-z0-9]+','-',team.lower()).strip('-')

def get(url,root,key):
    with urlopen(url,timeout=18) as req:
        b=req.read()
    stamp=datetime.now(timezone.utc).isoformat().replace('+00:00','Z')
    file=f'supplement/{key}.html.gz'
    with (root/file).open('xb') as f:
        f.write(gzip.compress(b,mtime=0))
    return b.decode(),dict(url=url,captured=stamp,file=file,sha256_raw=hashlib.sha256(b).hexdigest())

def parse(s,stamp,*,allow_unlisted_ml=False):
    partial={}
    t=s.split('<table class="odds">')[1].split('</table>')[0]
    parts=re.findall(r'<tr[^>]*>(.*?)</tr>',t,re.S)
    rows=[[strip(v) for v in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>',r,re.S)] for r in parts[:7]]
    if len(rows)!=7 or not all(rows[i+1][0].endswith(k) for i,k in enumerate(['Moneyline','Moneyline','Spread','Spread','Over Total','Under Total'])):
        return {}
    for i,b in enumerate(rows[0][2:],2):
        if b not in ('DK','FD','BR','365','FAN'):
            continue
        try:
            a,h,sa,sh,o,u=(r[i].replace('−','-') for r in rows[1:])
            (al,ap),(hl,hp),(ol,op),(ul,up)=(v.split() for v in (sa,sh,o,u))
            if not math.isfinite(float(al)) or float(al)!=-float(hl) or float(ol)!=float(ul) or not 0<float(ol)<400:
                continue
            unlisted=allow_unlisted_ml and a==h=='-'
            keys=['away_ats','home_ats','over','under']
            prices=list(map(int,[ap,hp,op,up]))
            if not unlisted:
                keys=['away_ml','home_ml']+keys
                prices=[int(a),int(h)]+prices
            if any(abs(v)<100 for v in prices):
                continue
            q=dict(book={'DK':'Draft Kings','FD':'FanDuel','BR':'BetRivers','FAN':'Fanatics','365':'bet365'}[b],
                        captured=stamp,home_line=float(hl),total=float(ol),
                        **dict(zip(keys,prices)))
            if not unlisted:
                return q
            if not partial:
                partial=q
        except (ValueError,IndexError):
            continue
    return partial

def recover_quote(s,stamp,existing):
    # One book and timestamp per event. Never erase an existing contract
    # or replace complete pairs with equally complete alternatives.
    q=parse(s,stamp,allow_unlisted_ml=True)
    if not q or not set(existing)<set(q):
        return {}
    return q

def recover(day,root,games):
    root=Path(root)
    (root/'supplement').mkdir(parents=True,exist_ok=True)
    board,source=get('https://betsharp.com/ncaab/?day='+day,root,'betsharp')
    cards={x.split('"')[1]:x.split('</a>')[0] for x in board.split('<a class="card panel"')[1:]}
    def one(g):
        path='/ncaab/game/'+day+'-'+slug(g['away'])+'-at-'+slug(g['home'])
        row=dict(id=g['id'],quote={})
        try:
            c=cards[path]
            ms=int(re.search('data-start="([0-9]+)"',c).group(1))
            if 'data-state="pre"' not in c or datetime.fromtimestamp(ms/1000,timezone.utc)!=datetime.fromisoformat(g['start'].replace('Z','+00:00')):
                raise ValueError('status or start differs')
            if 'Odds not posted yet' in c or (' KAL ' in strip(c) and '1 book' in strip(c)):
                row['reason']='no book at capture'
                return row
            s,src=get('https://betsharp.com'+path,root,g['id'])
            row.update(src)
            identity=re.search(r'data-live="([0-9]+)" data-state="pre" data-start="([0-9]+)"',c)
            if not identity or identity.group(0) not in s:
                raise ValueError('detail page identity or status differs')
            if datetime.fromisoformat(src['captured'].replace('Z','+00:00')).timestamp()>=ms/1000:
                raise ValueError('past start')
            row['quote']=recover_quote(s,src['captured'],g['quote'])
            if not row['quote']:
                row['reason']='no strictly broader same-book quote'
        except Exception as e:
            row['reason']=str(e)
        return row
    with ThreadPoolExecutor(5) as p:
        out=list(p.map(one,[g for g in games if g['league']=='CBB' and len(g['quote'])<10]))
    with (root/'supplement.json').open('x') as f:
        json.dump(dict(source=source,rows=out),f,indent=2)
    return out

if __name__=='__main__':
    import sys
    root=Path(sys.argv[2])
    for r in recover(sys.argv[1],root,json.loads((root/'slate.json').read_text())):
        print(r['id'],r['quote'].get('book'),r.get('reason'))
