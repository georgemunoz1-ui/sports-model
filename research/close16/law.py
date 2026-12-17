"""Isolated research only. Home minus away, OT included, no market inputs."""
import numpy as np
from functools import lru_cache
from collections import defaultdict
M=np.arange(-120,121)
T=np.arange(481)
def check(cond,why):
    if not cond: raise ValueError(why)

def mixture(h,a,states=None):
    # Each team half. Preserve old overlapping-window weights. Conditioning
    # reweights once per team, never imputes a missing box as a DNP.
    w=defaultdict(float)
    for i,seq in enumerate((h,a)):
        seq=seq[-15:]
        check(len(seq)==15 and len(set(e for e,_,_ in seq))==15,'history')
        sub=[]
        for j,(event,x,y) in enumerate(seq):
            if states is not None and not states[i][event]: continue
            sub.append(((event,x,y) if not i else (event,y,x),[2,5,11][j//5]))
        den=sum(n for _,n in sub)
        check(len(sub)>=3,'thin conditioning sample')
        for k,n in sub:w[k]+=n/(2*den)
    check(len({k[0] for k in w})==len(w),'inconsistent paired orientation')
    return w

@lru_cache(maxsize=4096)
def old(x,y):
    # Conditional geometric margin and independent lower score, as in support16.
    p=.1**np.abs(M-(x-y));p[M==0]=0;p/=p.sum()
    lo=.1**np.abs(np.arange(241)-min(x,y));lo/=lo.sum()
    mass=np.zeros(481);mass[::2]=lo
    folded=np.bincount(abs(M),weights=p)
    return p,np.convolve(folded,mass)[:481]

def normal(z,mu,sd):
    return np.exp(-.5*((z[None,:]-mu[:,None])/sd)**2)

def law(w,repair,full=False,one_factor=1.):
    x,y,v=np.array([(x,y,v) for (_,x,y),v in w.items()]).T
    check(np.isclose(v.sum(),1) and (v>0).all() and (x!=y).all() and (abs(x-y)<100).all() and (x+y<410).all(),'centers')
    if not repair:
        p,q=map(np.array,zip(*(old(int(i),int(j)) for i,j in zip(x,y))))
        return v@p,v@q
    # Fixed challenger. Shrink deviations around the same matchup means.
    # Restore within-game variation with integer kernels, removing final ties.
    def center(t):return .70*t+.30*(v@t)
    pm=normal(M,center(x-y),10.)
    pm[:,M==0]=0
    pm/=pm.sum(1,keepdims=True)
    # Previous-season correction within each side of each matchup component.
    check(.1<one_factor<3, 'factor')
    for sign in (-1,1):
        side=M*sign>0
        prior=pm[:,side].sum(1)
        pm[:,M==sign]*=one_factor
        pm[:,side]*=(prior/pm[:,side].sum(1))[:,None]
    qt=normal(T,center(x+y),14.)
    # Conditional total given center and margin. Restrict to valid score pairs.
    # Reverse parity prefix sums enforce total >= |margin|.
    tail=np.zeros_like(qt)
    for k in [0,1]:tail[:,k::2]=np.cumsum(qt[:,k::2][:,::-1],axis=1)[:,::-1]
    weighted=v[:,None]*pm/tail[:,abs(M)]
    cumulative=np.zeros_like(qt)
    cumulative[:,0:121]=weighted[:,120:]+weighted[:,120::-1]
    for k in [0,1]: cumulative[:,k::2]=np.cumsum(cumulative[:,k::2],axis=1)
    p=v@pm;q=(qt*cumulative).sum(0)
    check(abs(p.sum()-1)<1e-10 and abs(q.sum()-1)<1e-10 and p[120]==0,'mass')
    if not full:return p,q
    joint=(weighted.T@qt)*((T>=abs(M[:,None]))&((T-M[:,None])%2==0))
    check(np.max(abs(joint.sum(0)-q))<1e-12 and np.max(abs(joint.sum(1)-p))<1e-12,'all endpoints')
    return p,q,joint
