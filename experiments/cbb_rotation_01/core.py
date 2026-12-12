from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import pandas as pd,numpy as np
PT=ZoneInfo('America/Los_Angeles')
def require(x,msg):
 if not x: raise ValueError(msg)
def clock(s):
 x=pd.Timestamp(s)
 require(x.tzinfo is not None,'Naive timestamp')
 return x.timestamp()
def eligibility(frame):
 d=frame.copy()
 require(d.id.is_unique and len(d)>0,'Event identity')
 require((d.day<'2026-12-11').all(),'Quarantined date')
 require((d.tip>d.feature_cutoff).all(),'Not pregame')
 days=pd.to_datetime(d.tip,unit='s',utc=True).dt.tz_convert('America/Los_Angeles').dt.strftime('%Y-%m-%d')
 require(d.day.eq(days).all(),'Pacific date mismatch')
 require(((d.latest_box_tip+172800<d.feature_cutoff)|(d.latest_box_tip.isna()&d.prior_H.eq(0)&d.prior_A.eq(0))).all(),'Box clock')
 d['phase']=pd.cut(d[['prior_H','prior_A']].min(axis=1),[-1,4,9,np.inf],labels=['0-4','5-9','10+']).astype(str)
 return d
def legal(m,t,b):
 h=np.floor((t+m)/2+b[:,0]+.5);a=np.floor((t-m)/2+b[:,1]+.5);ok=(h>=0)&(a>=0)&(h!=a)
 return (h[ok]-a[ok]).astype(int),(h[ok]+a[ok]).astype(int)
def crps(x,y):
 low=x.min();z=np.bincount(x-low);f=z.cumsum()/len(x)
 return ((f-(np.arange(len(f))+low>=y))**2).sum()+max(0,low-y)+max(0,y-x.max())
def paired(panel,x,metrics):
 rows=[]
 for key in metrics:
  z=x[x.heavy] if key=='fav_bias' else x
  days,di=np.unique(z.day,return_inverse=True);n=len(days)
  w=np.random.default_rng(12122026).multinomial(n,np.ones(n)/n,2000)
  pairs=z[['A_'+key,'R_'+key]].values
  avg=pairs.mean(0)
  bs=(w@np.stack([np.bincount(di,weights=v) for v in pairs.T],axis=1))/(w@np.bincount(di))[:,None]
  if 'RMSE' in key:avg=np.sqrt(avg);bs=np.sqrt(bs)
  if 'bias' in key and key!='fav_bias':test=abs(avg[1])<=1.5
  else:test=abs(avg[1])<abs(avg[0])
  delta=np.abs(avg) if 'bias' in key else avg;draws=np.abs(bs) if 'bias' in key else bs
  lo,hi=np.quantile(draws[:,1]-draws[:,0],[.025,.975])
  if key.startswith('ATS'):test=test and avg[1] < (.5 if key=='ATS_Brier' else np.log(2))
  rows.append(dict(panel=panel,metric=key,n=len(z),slates=n,control=avg[0],candidate=avg[1],delta=delta[1]-delta[0],lo95=lo,hi95=hi,numerical_pass=bool(test)))
 return rows
