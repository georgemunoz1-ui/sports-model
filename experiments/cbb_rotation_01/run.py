"""CBB-Rotation-01. Isolated research evaluation entry point for hosted Actions only."""
from pathlib import Path
import hashlib,json,os
import pandas as pd,numpy as np
COL=['returning','top5','overlap','starter_stability']
from core import paired,crps,legal,eligibility
def verify_platform():
 if (os.getenv('GITHUB_ACTIONS')!='true' or os.getenv('RUNNER_ENVIRONMENT')!='github-hosted'
  or os.getenv('GITHUB_REPOSITORY')!='georgemunoz1-ui/sports-model' or not os.getenv('GITHUB_RUN_ID')):
  raise RuntimeError('Hosted repository run required')
 for line in Path('model-inputs.sha256').read_text().splitlines():
  digest,key=line.split('  ',1)
  if hashlib.sha256(Path(key).read_bytes()).hexdigest()!=digest:raise ValueError('Drift '+key)
def validate(d):
 eligibility(d)
 f=d[d.year==2026];q=d[d.year==2027]
 assert (len(f),len(q))==(1310,1712) and f.day.max()<q.day.min() and f.tip.max()+172800<q.feature_cutoff.min()
 for s in 'ha':
  ts=d[s+'_last_tip']
  assert (ts.isna()|(ts+172800<d.feature_cutoff)).all()
 for z in (f,q):
  u=z[z.eligible]
  assert np.isfinite(u[COL]).all().all() and (u[COL].abs()<=1.00000001).all().all()
  assert (u[['h_old','a_old']].min(axis=1)>=10).all() and (u[['h_boxes','a_boxes']].min(axis=1)>=3).all()
  assert u[['prior_H','prior_A']].min(axis=1).between(3,9).all()
 return f[f.eligible].copy(),q.copy()
def fit(z):
 x=z[COL].to_numpy();y=(z.margin-z.R_m).to_numpy()
 scale=np.sqrt(np.mean(x*x,axis=0));scale[scale==0]=1
 w=x/scale
 return np.linalg.solve(w.T@w+len(w)*np.eye(len(COL)),w.T@y)/scale
def adjust(features,w):
 return np.clip(features[COL].to_numpy()@w,-2,2)
def errors(q,lines):
 b=np.load('bank.npy');assert b.shape==(5754,2)
 rows=[]
 for r in q.itertuples():
  row=dict(day=r.day,id=r.id,heavy=abs(r.A_m)>=10,active=r.eligible)
  for k in 'ARV':
   m=getattr(r,k+'_m');t=r.A_t if k=='A' else r.R_t
   x,y=legal(m,t,b);p=(x>0).mean();actual=r.margin>0
   vals=dict(margin_MAE=abs(m-r.margin),margin_RMSE=(m-r.margin)**2,margin_CRPS=crps(x,r.margin),total_CRPS=crps(y,r.total),margin_bias=m-r.margin,fav_bias=np.sign(r.A_m)*(m-r.margin),winner_Brier=(p-actual)**2,winner_logloss=-np.log(p if actual else 1-p))
   if r.id in lines:
    c=lines[r.id];assert c.day==r.day and c.actual_margin==r.margin and c.home_spread%1==.5
    v=(x+c.home_spread>0).mean();obs=r.margin+c.home_spread>0
    if k=='A':assert abs(v-c.control)<1e-9
    vals.update(ATS_Brier=2*(v-obs)**2,ATS_logloss=-np.log(v if obs else 1-v),direction_correct=float((m+c.home_spread)*(r.margin+c.home_spread)>0) if m+c.home_spread!=0 else np.nan)
   row.update({k+'_'+key:v for key,v in vals.items()})
  rows.append(row)
 return pd.DataFrame(rows)
def main():
 verify_platform()
 assert __debug__ and os.environ['GITHUB_REF']=='refs/heads/research/cbb-rotation-01-20261212'
 frames=[pd.read_csv(path,float_precision='round_trip') for path in ['prior.csv.gz','evaluation.csv.gz']]
 train,q=validate(pd.concat(frames,ignore_index=True));w=fit(train)
 assert len(train)==1310 and q.eligible.sum()==1063
 a=q.eligible;q['V_m']=q.R_m.copy()
 q.loc[a,'V_m']+=adjust(q.loc[a,COL],w)
 assert (q.loc[~a,'V_m']==q.loc[~a,'R_m']).all() and (q.V_m-q.R_m).abs().max()<=2.00000001
 assert np.allclose(adjust(-q.loc[a,COL],w),-adjust(q.loc[a,COL],w))
 lines={r.event:r for r in pd.read_csv('contracts.csv',float_precision='round_trip').itertuples()}
 e=errors(q,lines);assert e.A_ATS_Brier.count()==len(lines)==164
 results=[]
 for ref in ['A','R']:
  tmp=e[['id','day','heavy','active']+[k for k in e if k.startswith((ref+'_','V_'))]].copy()
  tmp.columns=[('A'+k[1:] if k.startswith(ref+'_') else 'R'+k[1:] if k.startswith('V_') else k) for k in tmp]
  for tag,df in [('all',tmp),('eligible',tmp[tmp.active])]:
   results+=paired(ref+' vs Rotation / '+tag,df,['margin_MAE','margin_RMSE','margin_CRPS','total_CRPS','winner_Brier','winner_logloss','margin_bias','fav_bias'])
   results+=paired(ref+' vs Rotation / ATS '+tag,df.dropna(subset=['A_ATS_Brier']),['ATS_Brier','ATS_logloss'])
 o=Path('hosted-results');o.mkdir(exist_ok=False)
 pd.DataFrame(results).to_csv(o/'scores.csv',index=False);e.to_csv(o/'paired.csv',index=False)
 q[['id','day','feature_cutoff','R_m','V_m','A_m','eligible']].to_csv(o/'margins.csv',index=False)
 (o/'record.json').write_text(json.dumps(dict(candidate='CBB-Rotation-01',run=os.environ['GITHUB_RUN_ID'],sha=os.environ['GITHUB_SHA'],trained_through=train.day.max(),coef=dict(zip(COL,w)),status='DEVELOPMENT_ONLY',promotion=False,action='OFF',units=0),indent=2))

 summarize(o,q,e,lines)

def summarize(o,q,e,lines):
 d=q[q.id.isin(lines)].copy()
 for r in d.itertuples():
  l=lines[r.id]
  assert (pd.Timestamp(l.capture)<=pd.Timestamp(l.cutoff)<=pd.Timestamp(l.issued)<pd.Timestamp(l.tip))
  assert r.feature_cutoff<=pd.Timestamp(l.cutoff).timestamp()+0.000001
 d['spread']=d.id.map({k:v.home_spread for k,v in lines.items()})
 d['y']=d.spread+d.margin
 for k in 'ARV':
  d[k]=d[k+'_m']+d.spread
  d[k+'_cover']=d[k]*d.y>0
 assert (len(d),d.eligible.sum(),d.A_cover.sum(),d.R_cover.sum())==(164,162,87,69)
 switches=d.A*d.R<0
 assert switches.sum()==56 and (switches&(d.R.abs()<2)).sum()==42 and (switches&((d.R-d.A).abs()<2)).sum()==12
 groups={'all':d.id.notna(),'eligible':d.eligible,'A vs R switches':switches,'A vs R unchanged':d.A*d.R>0,
 'A vs R switches with R within 2 of line':switches&(d.R.abs()<2),
 'A vs R switches with projections within 2':switches&((d.R-d.A).abs()<2),
 'A vs V switches':d.A*d.V<0,'R vs V switches':d.R*d.V<0,'V restores A':switches&(d.V*d.A>0),
 'V opposes both':(d.A*d.R>0)&(d.V*d.A<0)}
 for day in sorted(d.day.unique()):
  groups[day]=d.day==day
 for k in 'ARV':
  for a,b in [(0,2),(2,4),(4,6),(6,np.inf)]:
   groups[f'{k} vs line [{a},{b})']=(d[k].abs()>=a)&(d[k].abs()<b)
 rec=[]
 for name,mask in groups.items():
  z=d[mask]
  row=dict(cohort=name,n=len(z),dates=z.day.nunique())
  for k in 'ARV':
   row[k+'_win']=int(z[k+'_cover'].sum());row[k+'_loss']=int((z[k]*z.y<0).sum());row[k+'_tied']=int((z[k]*z.y==0).sum())
  rec.append(row)
 pd.DataFrame(rec).to_csv(o/'directions.csv',index=False)
 d[['id','day','eligible','spread','y','A','R','V','A_cover','R_cover','V_cover']].to_csv(o/'contracts_scored.csv',index=False)
 for name in ['record.json','directions.csv','scores.csv']:
  print(name,(o/name).read_text(),flush=True)
 (o/'sha256.txt').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in sorted(o.iterdir())))
 print((o/'sha256.txt').read_text(),flush=True)
if __name__=='__main__':main()
