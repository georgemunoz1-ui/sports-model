"""Integer joint score settlement. Each side keeps its own quoted threshold."""
import numpy as np

def counts(joint, requests):
    """Each request is (margin or total, threshold, higher wins)."""
    h = np.asarray(joint)
    if h.ndim != 2 or h.dtype.kind not in 'ui' or not h.size or h.min()<0 or int(h.max())*h.size>=2**63:
        raise ValueError('invalid score histogram')
    a,b=np.nonzero(h)
    if not len(a): raise ValueError('empty')
    n=int(h.sum())
    out=[None]*len(requests)
    for label,v in [('margin',a-b),('total',a+b)]:
        ix=[i for i,r in enumerate(requests) if r[0]==label]
        if not ix: continue
        t=np.array([requests[i][1] for i in ix],dtype=float)
        if not np.all(np.isfinite(t)) or not np.all(t*2==np.round(t*2)) or np.any(abs(t)>1e6):
            raise ValueError('unsupported line')
        lo=int(v.min())
        cdf=np.zeros(int(v.max())-lo+2,dtype=np.int64)
        np.add.at(cdf,v-lo+1,h[a,b].astype(np.int64))
        np.cumsum(cdf,out=cdf)
        low=cdf[np.clip(np.ceil(t).astype(int)-lo,0,len(cdf)-1)]
        high=n-cdf[np.clip(np.floor(t).astype(int)-lo+1,0,len(cdf)-1)]
        for i,l,u in zip(ix,low.tolist(),high.tolist()):
            if type(requests[i][2]) is not bool: raise ValueError('direction')
            out[i]=(u,n-l-u,l) if requests[i][2] else (l,n-l-u,u)
    if None in out: raise ValueError('unknown variable')
    return out
