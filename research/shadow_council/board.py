"""Human-readable export. Use freeze.json for exact probabilities and pushes."""
import csv
from .lab_bridge import LAB, POOL
from .freeze import MARKETS, FORM, ANALOG, PRIOR


def export(f,path):
    with path.open('x',newline='') as stream:
        w=csv.writer(stream,lineterminator='\n')
        lab = f['schema']=='council.shadow.v3'
        w.writerow(['Track','Event','Away','Home','Start UTC','Contract','Line','Form','Analog',
                    'Prior season',*(['Lab team','65/35 pool','History reference'] if lab else []),'Native','Market fair','Book','Captured UTC','Hold or limitation'])
        for r in f['rows']:
            for key in MARKETS:
                c=r.get('cells',{}).get(key,{})
                q=r.get('quote',{})
                def probability(p):
                    if not p:
                        return ''
                    return ' / '.join(f'{v:.2%}' for v in p) if len(p)==3 else f'{p[0]:.2%}'
                notes=[r.get('hold'),c.get('hold'),*r.get('issues',[])]
                if 'incumbent' not in c.get('arms',{}):
                    notes.append(r.get('context') or 'No native control')
                if not c.get('market'):
                    notes.append('No paired market')
                w.writerow([r['league'],r['id'],r['away'],r['home'],r['start'],
                    {'ML':'1X2 home / away / draw' if r['league']=='MLS' else 'ML home',
                     'ATS':'ATS home','OU':'Total over'}[key],c.get('line'),
                    *[probability(c.get('arms',{}).get(name,{}).get('p'))
                      for name in (FORM,ANALOG,PRIOR,*([LAB,POOL,'reference'] if lab else []),'incumbent')],probability(c.get('market')),
                    q.get('book'),q.get('captured'),' | '.join(n for n in notes if n)])
