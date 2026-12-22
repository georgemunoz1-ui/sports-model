"""Bridge point-in-time final observations to a price-blind joint score law."""
from research.council_lab import team
from .models import distribution, require

LAB = team.METHOD
POOL = 'lab.native65_team35.v1'


def law(history, g, observed, cutoff):
    lg = g['league']
    code = 'CFB-'+lg if lg in ('FBS','FCS') else lg
    # The schedule timestamp is kickoff, not completion. The bound history
    # receipt is a conservative upper bound on when final status was observed.
    data = [dict(event_id=k, home=h, away=a, home_score=x, away_score=y,
                 completed_at=observed, league=code)
            for k,(h,a,x,y,_,_) in history.items() if x!=y or lg in ('NFL','MLS')]
    def calc(h,a):
        return team.forecast(code,h,a,data,cutoff)
    x = calc(g['hid'],g['aid'])
    pairs = x.pop('pairs')
    if g['neutral']:
        pairs.extend([a,h,p] for h,a,p in calc(g['aid'],g['hid'])['pairs'])
    x.update(observed_by=observed, cutoff=cutoff, neutral_average=g['neutral'])
    return distribution(*zip(*pairs),lg), x


def pool(inc, lab):
    unknown = inc['push'] is None or lab['push'] is None
    weights = [.65,.35] if unknown else [.65*(1-inc['push']),.35*(1-lab['push'])]
    n = sum(weights)
    require(n > 0 and len(inc['p']) == len(lab['p']), 'incompatible laws')
    return dict(p=[(weights[0]*a+weights[1]*b)/n for a,b in zip(inc['p'],lab['p'])],
                push=None if unknown else max(0.,1-n))
