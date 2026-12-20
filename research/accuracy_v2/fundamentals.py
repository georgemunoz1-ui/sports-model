"""Market-blind challengers. Fixed research priors in score units, no qualification.

The Gaussian attack/defense and Davidson heads are competing models, not
a shared settlement distribution. Timing uses result availability, never
future scores. All parameters must be chosen before the evaluation fold.
"""
from datetime import datetime, timedelta, timezone
from math import exp, isfinite, log, sqrt
from collections import defaultdict
import numpy as np

# score level, observation SD per side, tie mass at equal strength.
# Placeholders for historical screening. Zero draw mass for decisive contracts.
PRIORS = {
    "NFL": (22.,10.,.005), "CFB-FBS": (28.,14.,0.), "CFB-FCS": (26.,14.,0.),
    "NBA": (112.,12.,0.), "WNBA": (81.,10.,0.), "CBB": (73.,11.,0.),
    "NHL": (3.,1.7,0.), "MLS": (1.4,1.2,.25), "MLB": (4.5,3.,0.),
}


def _clock(x):
    d = datetime.fromisoformat(x.replace("Z","+00:00"))
    if d.utcoffset() is None:
        raise ValueError("TIME_ZONE_REQUIRED")
    return d.astimezone(timezone.utc)


def _require(ok):
    if not ok:
        raise ValueError("INVALID_FUNDAMENTALS_INPUT")


def _num(x):
    return type(x) in (int,float) and isfinite(x)


class ScoreFilter:
    """State = baseline, home margin, then attack and suppression per team."""
    def __init__(self, league, *, process_sd, rho):
        base, noise, _ = PRIORS[league]
        _require(_num(process_sd) and process_sd>=0 and _num(rho) and abs(rho)<1)
        self.x = np.array([base,0.])
        self.P = np.diag([noise**2,(noise*.4)**2])
        self.R = noise**2 * np.array([[1.,rho],[rho,1.]])
        self.process_sd = process_sd
        self.teams = {}
        self.last = None

    def advance(self, when):
        if self.last is not None:
            days = (when-self.last).total_seconds()/86400.
            _require(days>=0)
            self.P.flat[::len(self.P)+1] += days*self.process_sd**2
        self.last = when

    def design(self, home, away, neutral=False):
        _require(home!=away and type(neutral) is bool)
        for t in (home,away):
            if t not in self.teams:
                self.teams[t] = len(self.x)
                self.x = np.pad(self.x,(0,2))
                self.P = np.pad(self.P,((0,2),(0,2)))
                self.P[-2:,-2:] = np.eye(2)*self.R[0,0]*.25
        h,a = self.teams[home],self.teams[away]
        H = np.zeros((2,len(self.x)))
        H[:,0] = 1.
        if not neutral:
            H[:,1] = [.5,-.5]
        H[0,h],H[0,a+1] = 1.,-1.
        H[1,a],H[1,h+1] = 1.,-1.
        return H

    def moments(self, H):
        return H @ self.x, H @ self.P @ H.T + self.R

    def update(self, H, scores):
        mu, S = self.moments(H)
        HP = H @ self.P
        K = np.linalg.solve(S, HP).T
        self.x += K @ (scores-mu)
        # Exact rank-two update includes all cross-team covariances.
        self.P -= K @ HP
        self.P = (self.P+self.P.T)*.5


def _davidson(train, cutoff, half_life, ridge, draw_prior):
    """Penalized time-weighted Davidson likelihood, joint HCA and log tie term.

    Sparse design via bincount. Diagonal PSD upper bound on the Hessian
    follows from (a+b+c)^2 <= 3*(a²+b²+c²) and Var(score)<=1/4.
    """
    ids = {t:i for i,t in enumerate(sorted({r[k] for r in train for k in ('home_team','away_team')}))}
    h = np.array([ids[r['home_team']] for r in train],dtype=int)
    a = np.array([ids[r['away_team']] for r in train],dtype=int)
    venue = np.array([float(not r['neutral']) for r in train])
    y = np.sign([r['home_score']-r['away_score'] for r in train])
    w = np.array([2.**(-((cutoff-r['end']).total_seconds()/86400.)/half_life) for r in train])
    if not draw_prior and (y==0).any():
        raise ValueError('DRAW_OUTSIDE_CONTRACT')
    prior = log(2*draw_prior/(1-draw_prior)) if draw_prior else -np.inf
    theta = np.zeros(len(ids)+2)
    def count(i,v):
        return np.bincount(i,weights=v,minlength=len(ids))
    denom = ridge + np.r_[count(h,w)+count(a,w), w@venue, w.sum()]
    for _ in range(300):
        eta = theta[h]-theta[a]+theta[-2]*venue
        z = np.vstack([eta/2,-eta/2,np.full(len(y),prior+theta[-1])])
        p = np.exp(z-z.max(axis=0))
        p /= p.sum(axis=0)
        d = w*(p[0]-p[1]-y)/2.
        grad = ridge*theta+np.r_[count(h,d)-count(a,d),d@venue,w@(p[2]-(y==0))]
        if np.max(np.abs(grad))<1e-6:
            break
        theta -= grad/denom

    def predict(row):
        def strength(t):
            return theta[ids[t]] if t in ids else 0.
        eta = strength(row['home_team'])-strength(row['away_team']) + theta[-2]*(not row['neutral'])
        z = np.array([eta/2,prior+theta[-1],-eta/2])
        p = np.exp(z-z.max())
        return tuple(map(float,p/p.sum()))
    return predict


def walk_forward(rows, *, league='NFL', half_life=180., ridge=2., process_sd=None, rho=0.):
    """One frozen fit per fold. A fold starts at its earliest kickoff.
    Only results resolved strictly before that boundary enter training.
    """
    _require(league in PRIORS and _num(half_life) and half_life>0 and _num(ridge) and ridge>0)
    _, noise, draw_prior = PRIORS[league]
    model = ScoreFilter(league, process_sd=noise*.01 if process_sd is None else process_sd, rho=rho)
    groups = defaultdict(list)
    seen = set()
    for r in rows:
        key, h, a = r['event_id'],r['home_team'],r['away_team']
        _require(all(isinstance(x,str) and x.strip()==x and x for x in (key,h,a))
                 and key not in seen and h!=a and r.get('league',league)==league)
        seen.add(key)
        start = _clock(r['start_time_utc'])
        end = _clock(r['resolved_at_utc'])
        neutral = r.get('neutral',False)
        _require(end>start and type(neutral) is bool and all(_num(x) and x>=0 and int(x)==x
                 for x in (r['home_score'],r['away_score'])))
        fold = r.get('fold',start.isoformat())
        _require(type(fold) in (str,int) and str(fold).strip())
        groups[fold].append(dict(event_id=key,home_team=h,away_team=a,start=start,end=end,
                                 home_score=r['home_score'],away_score=r['away_score'],neutral=neutral))
    ordered = sorted((min(r['start'] for r in group),str(f),f) for f,group in groups.items())
    _require(len({t for t,_,_ in ordered})==len(ordered))
    results = sorted((r for g in groups.values() for r in g),key=lambda r:(r['end'],r['event_id']))
    def design(r):
        return model.design(r['home_team'],r['away_team'],r['neutral'])
    train, out = [], []
    for cutoff,_,fold in ordered:
        while len(train)<len(results) and results[len(train)]['end']<cutoff:
            r = results[len(train)]
            model.advance(r['end'])
            model.update(design(r),np.array([r['home_score'],r['away_score']]))
            train.append(r)
        model.advance(cutoff)
        predict = _davidson(train,cutoff,half_life,ridge,draw_prior)
        for r in sorted(groups[fold],key=lambda x:x['event_id']):
            mu,S = model.moments(design(r))
            hp,tp,ap = predict(r)
            out.append(dict(event_id=r['event_id'],fold=fold,n_train=len(train),
                            home_mean=float(mu[0]),away_mean=float(mu[1]),
                            margin_sd=sqrt(S[0,0]+S[1,1]-2*S[0,1]),
                            total_sd=sqrt(S[0,0]+S[1,1]+2*S[0,1]),
                            home_p=hp,tie_p=tp,away_p=ap,home_decided=hp/(hp+ap)))
    return out


def nfl_weekly(rows, **options):
    """Historical week order proxy. No source-time or prospective claim."""
    fixtures = []
    for r in rows:
        y,w = r['season'],r['week']
        key = r['game_id']
        year,week,away,home = key.split('_')
        _require((year,week)==(str(y),f'{w:02d}') and 1<=w<=18)
        start = datetime(y,9,1,tzinfo=timezone.utc)+timedelta(weeks=w-1)
        margin,total = r['home_margin'],r['total_points']
        fixtures.append(dict(event_id=key,fold=f'{year}_{week}',home_team=home,away_team=away,
                             start_time_utc=start.isoformat(),resolved_at_utc=(start+timedelta(days=6)).isoformat(),
                             home_score=(total+margin)/2,away_score=(total-margin)/2,neutral=r.get('neutral',False)))
    return walk_forward(fixtures,league='NFL',**options)


def empirical_bayes(means, exposures, within_variance):
    """Normal-normal EB on earlier team summaries, with known per-unit noise.
    Method-of-moments between-team variance removes heteroskedastic sampling noise.
    """
    _require(len(means)==len(exposures)>=2 and _num(within_variance) and within_variance>0)
    _require(all(_num(x) for x in means) and all(_num(n) and n>0 for n in exposures))
    x = np.asarray(means,dtype=float)
    v = within_variance/np.asarray(exposures,dtype=float)
    tau2 = max(0.,float(x.var(ddof=1)-v.mean()))
    center = float(np.average(x,weights=1/(tau2+v)))
    weights = tau2/(tau2+v)
    return dict(center=center,between_variance=tau2,weights=weights.tolist(),
                posterior=(center+weights*(x-center)).tolist())


def basketball_points(possessions, attempts_per_possession, shots, ft_attempts_per_possession, ft_rate):
    """Expected points from disjoint zones (attempt share, points on make, accuracy).
    Attempts per possession includes second chances. Free throws are independent.
    """
    shots = list(shots)
    _require(all(_num(x) and x>=0 for x in
                 (possessions,attempts_per_possession,ft_attempts_per_possession,ft_rate))
             and ft_rate<=1 and shots and all(_num(s) and 0<=s<=1 and v in (2,3)
                 and _num(p) and 0<=p<=1 for s,v,p in shots)
             and abs(sum(s for s,_,_ in shots)-1)<1e-9)
    zones = [possessions*attempts_per_possession*s*v*p for s,v,p in shots]
    free = possessions*ft_attempts_per_possession*ft_rate
    return dict(zones=zones,free_throws=free,total=sum(zones)+free)


def tune_rapm(stints, *, cutoff_utc, penalties):
    """Expanding-game validation for signed five-v-five possessions.
    Inputs are completed games, with one resolution clock for every stint.
    Unseen players have zero prior impact. Ridge weights use possessions once.
    """
    cutoff = _clock(cutoff_utc)
    grid = sorted(set(penalties))
    _require(grid and all(_num(v) and v>0 for v in grid))
    games, records = {}, []
    seen = set()
    for r in stints:
        t, end = _clock(r['start_time_utc']),_clock(r['resolved_at_utc'])
        _require(t<end)
        if end>=cutoff:
            continue
        eid = r['event_id']
        key = eid,r['stint_id']
        _require(key not in seen and games.setdefault(eid,(t,end))==(t,end))
        seen.add(key)
        home,away = r['home_players'],r['away_players']
        n,d = r['possessions'],r['home_margin']
        _require(isinstance(home,(tuple,list)) and isinstance(away,(tuple,list))
                 and len(home)==len(away)==5 and len(set(home)|set(away))==10
                 and all(isinstance(i,str) and i.strip() for i in (*home,*away))
                 and _num(n) and n>0 and _num(d))
        records.append((t,end,{**dict.fromkeys(home,1.),**dict.fromkeys(away,-1.)},n,d*100/n))

    def fit(train,pen):
        players = sorted(set().union(*(r[2] for r in train)))
        X = np.array([[1.]+[r[2].get(i,0.) for i in players] for r in train])
        y = np.array([r[4] for r in train])
        xtw = X.T*np.array([r[3] for r in train])
        beta = np.linalg.solve(xtw@X+np.diag([0.]+[pen]*len(players)),xtw@y)
        return float(beta[0]),dict(zip(players,map(float,beta[1:])))

    losses = {p:0. for p in grid}
    total = 0.
    for day in sorted({r[0].date() for r in records}):
        train = [r for r in records if r[1].date()<day]
        if not train:
            continue
        test = [r for r in records if r[0].date()==day]
        total += sum(r[3] for r in test)
        for pen in grid:
            home,coef = fit(train,pen)
            for _,_,lineup,n,y in test:
                prediction = home+sum(v*coef.get(i,0.) for i,v in lineup.items())
                losses[pen] += n*(prediction-y)**2
    _require(total>0)
    best = min(grid,key=lambda p:(losses[p],-p))
    home,coef = fit(records,best)
    return dict(penalty=best,home_per_100=home,player_per_100=coef,
                validation_possessions=total,weighted_mse=losses[best]/total)
