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
def market_flag(record, name):
    value = record.get(name)
    return {"true": True, "false": False}.get(str(value).strip().lower())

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
 identity={k:r[k] for k in ("decision_cutoff","settlement","phase","scope","vintage","cohort") if r.get(k)}
 for k,v in identity.items():
  if b.get(m+'_'+k,b.get(k))!=v:
   raise ValueError(f"Card/grade {k} mismatch for {e} {m}")
 # Preserve evidence when provided. Absent legacy metadata remains unknown.
 result_evidence=dict(result_observed=g.get("result_observed_utc"),result_sha256=g.get("result_sha256"),
                      final_status=g.get("final_status"),market_input=market_flag(b,"market_input"))
 ext_evidence=dict(kind=b.get("external_kind"),source_sha256=b.get("external_source_sha256"),
                   retrieved=b.get("external_retrieved_utc"),market_input=market_flag(b,"external_market_input"))
 rows.append(dict(**identity,**result_evidence,slate=args.slate,event=e,league=lg,market=m,model=r['model_id'],side=r['side'],line=line,start=b['start_utc'],frozen=b[m+'_model_freeze_utc'],forecast_sha256=b['forecast_sha256'],grade=r['grade'],p=float(r['p_decisive']),point=point,actual=actual,line_center=center,external=dict(**ext_evidence,provider=b['external_source'] if m=='moneyline' else 'unavailable',p=external,observed=b['external_observed_utc'] if m=='moneyline' else None,line=None),price=dict(provider='displayed price pair',p=num(r['market_decisive_p']),observed=b[m+'_quote_observed_utc'],line=line)))
out=args.output
out.write_text(json.dumps(dict(scope='Corrected research grades only. NHL puck line has no point-center comparator. External and price probabilities conditional on decisive outcome for named side.',source_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (cp,gp,fp)},rows=rows),indent=2)+'\n')
