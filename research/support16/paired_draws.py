"""Resample the existing held final-score kernel. No prices or model changes."""
import gzip, json, random, os, struct, hashlib
def run(dest):
    if os.getenv('GITHUB_ACTIONS')!='true':
        raise RuntimeError('hosted only')
    report=json.loads((dest/'nba_summary.json').read_bytes())
    for r in report['rows']:
        seed=int(hashlib.sha256(('paired-v1|'+r['event_id']).encode()).hexdigest()[:16],16)
        rng=random.Random(seed)
        def geom():
            k=0
            while rng.randrange(10)==0:
                k+=1
            return k
        vals=bytearray()
        for _ in range(150000):
            h,a=rng.choice(r['pairs'])
            m=0
            while m==0:
                m=h-a+geom()-geom()
            low=-1
            while low<0:
                low=min(h,a)+geom()-geom()
            vals.extend(struct.pack('<HH',low+max(m,0),low+max(-m,0)))
        (dest/(r['id']+'.bin.gz')).write_bytes(gzip.compress(vals,mtime=0))
        r['draws']=dict(seed=str(seed),rng='Python MT19937',encoding='uint16 LE home,away',winner=100000,margin=150000,total=150000,sha256=hashlib.sha256(vals).hexdigest())
    (dest/'paired.json').write_text(json.dumps(report))
