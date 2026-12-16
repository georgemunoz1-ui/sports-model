"""Price-blind sensitivity laws only. Marginals must never be combined as joint scores."""
from collections import defaultdict
from math import fsum
import os,json

def write(root, track):
    if os.environ.get('GITHUB_ACTIONS')!='true':
        raise RuntimeError('host only')
    if track=='cbb':
        rows=json.loads((root/'cbb/native/card.json').read_text())['forecasts']
        data={}
        for r in rows:
            if r['forecast_status']!='FORECAST_GENERATED':
                continue
            d=r['distributions']['margin']
            base=dict(zip(d['support'],d['masses']))
            mean=fsum(k*v for k,v in base.items())
            # Stress assumption only. Stretch the portion beyond 15 by 25%,
            # capped at 5 points. Preserve nonzero margins and team symmetry.
            amount=min(5.,max(0.,abs(mean)-15.)*.25)
            direction=1 if mean>0 else -1
            law=defaultdict(float)
            for k,v in base.items():
                for shift,w in [(int(amount),1-amount%1),(int(amount)+1,amount%1)]:
                    m=k+direction*shift
                    if m==0:
                        law[-1]+=w*v/2
                        law[1]+=w*v/2
                    else:
                        law[m]+=w*v
            if abs(fsum(law.values())-1)>1e-9 or abs(fsum(k*v for k,v in law.items())-mean-direction*amount)>1e-7:
                raise ValueError('mass or moment')
            data[r['event_id']]=dict(mean=mean,shift=direction*amount,pmf=law)
        (root/'margin_stress.json').write_text(json.dumps(data,allow_nan=False))
    if track=='fbs':
        import numpy as np
        status=json.loads((root/'fbs/status.json').read_text())
        if status['arms'].get('joint',{}).get('status')!='DIAGNOSTIC':
            return
        pairs=np.load(root/'fbs/joint/forecast/draws/CFB_401932016/score_support.npy',allow_pickle=False)
        from collections import Counter
        counts=Counter(map(int,pairs[:,0]-pairs[:,1]))
        law={k:.96*v/len(pairs) for k,v in counts.items()}
        for sign in (-1,1):
            p=sum(n for k,n in counts.items() if sign*k>0)/len(pairs)
            for key in (3,7):
                law[sign*key]=law.get(sign*key,0)+.02*p
        if abs(fsum(law.values())-1)>1e-10:
            raise ValueError('mass')
        (root/'key_stress.json').write_text(json.dumps(law,allow_nan=False))
