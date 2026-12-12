"""Verify signed source evidence and publication/capture clocks before using a quote."""
import hashlib,json,math
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PT=ZoneInfo("America/Los_Angeles")
FIELDS=('event','home','away','tip')
def require(ok,reason):
    if not ok:raise ValueError(reason)
def wire(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
def digest(x):return hashlib.sha256(wire(x)).hexdigest()
def utc(s):
    t=datetime.fromisoformat(s.replace('Z','+00:00'))
    require(t.tzinfo is not None and t.utcoffset().total_seconds()==0,'explicit UTC required')
    return t.astimezone(timezone.utc)
def verify(record,role,key):
    payload=record['data']
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
        bytes.fromhex(record['signature']),wire([role,payload]))
    return payload
def qualified(pack,keys):
    require(set(keys)=={'source','witness','ledger'} and len({bytes.fromhex(k) for k in keys.values()})==3,'untrusted keys')
    q=verify(pack['publication'],'source',keys['source'])
    c=verify(pack['receipt'],'witness',keys['witness'])
    m=verify(pack['forecast'],'forecast',keys['ledger'])
    f=verify(pack['result'],'result',keys['ledger'])
    raw=bytes.fromhex(pack['raw_hex'])
    require(raw and hashlib.sha256(raw).hexdigest()==q['raw_sha256'],'raw source drift')
    require(c['quote_sha256']==digest(q) and c['forecast_sha256']==digest(m),'wrong signed quote or forecast')
    require(q['book']=='DraftKings' and q['kind']=='OPENING' and q['league']=='CBB'
            and q['market']=='FULL_GAME_SPREAD_INCLUDING_OT','contract')
    require(q['source_event'] and q['source_quote'] and q['provider'],'provider identity')
    require(all(q[k]==m[k]==f[k] for k in FIELDS) and q['home']!=q['away'],'identity mismatch')
    require(all(isinstance(q[k],str) and q[k].strip() for k in FIELDS),'missing ID')
    require(q['home_line']==-q['away_line'] and q['home_line']%1==.5 and abs(q['home_line'])<100,'signed lines')
    require(all(type(q[k])==int and abs(q[k])>=100 for k in ['home_price','away_price']),'paired prices')
    pub=utc(q['published_utc']);cap=utc(c['captured_utc']);cut=utc(m['cutoff_utc']);tip=utc(q['tip'])
    require(pub<=cap<cut<=utc(m['issued_utc'])<=utc(c['witnessed_utc'])<tip,'clock order')
    require(m['model_A']=='frozen_A' and m['model_R']=='nested_R' and m['market_blind'] is True,'parent')
    require(all(type(m[k]) in [float,int] and math.isfinite(m[k]) for k in ['margin_A','margin_R']),'margin')
    require(f['status']=='FINAL' and utc(f['available_utc'])>tip and f['home_score']!=f['away_score']
        and all(type(f[k])==int and 0<=f[k]<1000 for k in ['home_score','away_score']),'unverified final')
    day=tip.astimezone(PT).date()
    return dict(id=q['event'],home=q['home'],away=q['away'],day=day.isoformat(),season=day.year+int(day.month>=7),
        quote=q['source_quote'],source=q['provider'],raw=q['raw_sha256'],tip=tip.timestamp(),cut=cut.timestamp(),
        available=utc(f['available_utc']).timestamp(),a=m['margin_A'],r=m['margin_R'],line=q['home_line'],
        hp=q['home_price'],ap=q['away_price'],y=int(f['home_score']-f['away_score']+q['home_line']>0))
def admit(packs,keys,expected):
    rows=[qualified(p,keys) for p in packs]
    require(len(rows)==len({r['id'] for r in rows})==len(expected) and {r['id'] for r in rows}==set(expected),'duplicate or incomplete census')
    require(len(rows)==len({(r['source'],r['quote']) for r in rows}),'replayed quote')
    return rows
