import csv,hashlib,json
from pathlib import Path
import argparse
parser=argparse.ArgumentParser(description="Export a corrected native card and its settled tables for rolling research review.")
parser.add_argument("slate")
parser.add_argument("card", type=Path)
parser.add_argument("grades", type=Path)
parser.add_argument("fixtures", type=Path)
parser.add_argument("output", type=Path)
args=parser.parse_args()
read=lambda p:list(csv.DictReader(open(p)))
cp=args.card
gp=args.grades
fp=args.fixtures
c={x['event_id']:x for x in read(cp)}
f={x['event_id']:x for x in read(fp)}
num=lambda s:float(s) if s else None
rows=[]
for r in read(gp):
 e=r['event_id'];m=r['market'];b=c[e];g=f[e];line=num(r['line']); lg=r['league']
 external=num(b['external_decisive_comparison_probability']) if m=='moneyline' else None
 point=actual=center=None
 if m=='total' or (m=='spread' and lg!='NHL'):
  point=float(b['projected_total' if m=='total' else 'projected_home_margin']);actual=float(g['actual_total' if m=='total' else 'actual_home_margin'])
  center=-line if m=='spread' and r['side']=='home' else line
 if (r['league']!=b['league'] or r['selection']!=b[m+'_selection'] or line!=num(b[m+'_line']) or r['model_id']!=b[m+'_model_id'] or g['forecast_sha256']!=b['forecast_sha256'] or g['result_status']!='FINAL' or g[m+'_result']!=r['grade']):
  raise ValueError(f"Card/grade identity mismatch for {e} {m}")
 identity={k:r[k] for k in ("decision_cutoff","settlement","phase","scope","vintage") if r.get(k)}
 for k,v in identity.items():
  if b.get(m+'_'+k,b.get(k))!=v:
   raise ValueError(f"Card/grade {k} mismatch for {e} {m}")
 rows.append(dict(**identity,slate=args.slate,event=e,league=lg,market=m,model=r['model_id'],side=r['side'],line=line,start=b['start_utc'],frozen=b[m+'_model_freeze_utc'],forecast_sha256=b['forecast_sha256'],grade=r['grade'],p=float(r['p_decisive']),point=point,actual=actual,line_center=center,external=dict(provider=b['external_source'] if m=='moneyline' else 'unavailable',p=external,observed=b['external_observed_utc'] if m=='moneyline' else None,line=None),price=dict(provider='displayed price pair',p=num(r['market_decisive_p']),observed=b[m+'_quote_observed_utc'],line=line)))
out=args.output
out.write_text(json.dumps(dict(scope='Corrected research grades only. NHL puck line has no point-center comparator. External and price probabilities conditional on decisive outcome for named side.',source_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (cp,gp,fp)},rows=rows),indent=2)+'\n')
