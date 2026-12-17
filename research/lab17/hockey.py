"""NHL regulation, empty net, 3-on-3 and shootout, isolated research only."""
from pathlib import Path
import csv
import datetime as dt
import gzip
import hashlib
import json
import os
import urllib.request
import zipfile
import io
import numpy as np

ROOT = Path("data/research/distribution_replay_20261007/nhl")
OUT = Path("out/hockey")
SEED = 20261217
N = 20000
POLICY = dict(shadow_only=True, action_authority=False, official_units=0,
              promoted=False, model_id="nhl.endgame58.v1.shadow")


def audit_goalies(csvfile="/workspace/outputs/Full1152/Goalies.csv",
                  archive="/dev/shm/u16data/49851997783player-nhl.zip"):
    """Inspect original counts only, no resampling or inferred shot volumes."""
    raw = Path(archive).read_bytes()
    if hashlib.sha256(raw).hexdigest() != "31d790c503a33ee5539dd85e95ebf044b90899ac1ebca49a578f5b0b1a3f274c":
        raise ValueError("goalie archive mismatch")
    results = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z, open(csvfile, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            k, = [name for name in z.namelist() if name.startswith("ice_samples/")
                  and name.endswith("_"+r["ID"]+".npz")]
            y = np.load(io.BytesIO(z.read(k)), allow_pickle=False)["counts"]
            if y.dtype.kind not in "iu" or y.shape != (N,) or np.any(y < 0):
                raise ValueError(k)
            p = (y > float(r["Line"])).mean()
            if abs(y.mean()-float(r["Mean"]))>.00501 or abs(p*100-float(r["Over"][:-1]))>.00501:
                raise ValueError("line linkage "+k)
            h = np.bincount(y)
            results[r["ID"]] = dict(player=r["Player"], raw=k, mean=float(y.mean()),
                over=float(p), skewness=float(np.mean(((y-y.mean())/y.std())**3)) if y.std() else None,
                histogram=h.tolist(), distinct=int((h>0).sum()), p_max=float(h.max()/N),
                gaps=np.where((h==0) & (np.arange(len(h))>=y.min()))[0].tolist())
    return results


def hosted():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("hosted only")


def simulate(m, t, seed, home_gsax60, away_gsax60):
    """Fixed, untrained sensitivity assumptions. GSAx is per 60, positive prevents goals."""
    hosted()
    rng = np.random.default_rng(seed)
    # Remove 0.45 expected combined goals for endgame excess and tie settlement.
    rates = np.array([(t+m-.45)/2-away_gsax60,(t-m-.45)/2-home_gsax60])
    if not np.all(np.isfinite(rates)) or min(rates)<=0:
        raise ValueError("invalid scoring intensities")
    pace = rng.gamma(40,1/40,N)
    hz, az = rates[:,None]*pace/60
    h,a = rng.poisson(58*hz),rng.poisson(58*az)
    # Exact competing exponential hazards, re-evaluate the pull after each goal.
    remain = np.full(N,2.)
    ix = np.arange(N)
    while ix.size:
        gap = h[ix]-a[ix]
        pull = (abs(gap)==1)|(abs(gap)==2)
        hr = hz[ix]*np.where(pull,np.where(gap>0,5.,1.8),1.)
        ar = az[ix]*np.where(pull,np.where(gap<0,5.,1.8),1.)
        remain[ix] -= rng.exponential(1/(hr+ar))
        active = remain[ix]>0
        ix = ix[active]
        home = rng.random(ix.size)<(hr/(hr+ar))[active]
        h[ix] += home
        a[ix] += ~home
    ties = np.flatnonzero(h==a)
    # Three-on-three sudden death for five minutes. Otherwise best of 3 then paired rounds.
    ot = rng.exponential(1/(1.8*(hz[ties]+az[ties])))<=5
    win = rng.random(len(ties)) < rates[0]/rates.sum()
    so = np.flatnonzero(~ot)
    rounds = 3
    while so.size:
        gap = rng.binomial(rounds,.32,so.size)-rng.binomial(rounds,.32,so.size)
        win[so] = gap>0
        so = so[gap==0]
        rounds = 1
    h[ties] += win
    a[ties] += ~win
    assert not np.any(h==a)
    return h-a,h+a,len(ties)/N,float((~ot).sum()/N)


def metrics(x,p,y,market):
    assert np.all(np.diff(x)>0) and np.all(p>=0) and abs(p.sum()-1)<1e-9
    c = np.cumsum(p)
    r = {"crps":p@abs(x-y)-np.diff(x)@(c[:-1]*(1-c[:-1]))}
    for tail in [.05,.1]:
        lo,hi = x[np.searchsorted(c,[tail,1-tail])]
        key=str(round((1-2*tail)*100))
        r["coverage"+key] = float(lo<=y<=hi)
        r["width"+key] = float(hi-lo)
    events = {"win":lambda v:v>0,"one":lambda v:abs(v)==1,
              "two":lambda v:abs(v)==2,"home_minus1_5":lambda v:v>1,
              "away_minus1_5":lambda v:v< -1} if market=="margin" else {
              "over5_5":lambda v:v>5,"over6_5":lambda v:v>6}
    for key,fn in events.items():
        q,b = float(p[fn(x)].sum()),float(fn(y))
        r[key+"_p"],r[key+"_observed"]=q,b
        r[key+"_brier"]=2*(q-b)**2
        r[key+"_log"]=-np.log(max(1e-12,q if b else 1-q))
    return r


def backtest():
    hosted()
    data={}
    hashes={}
    for market in ("margin","total"):
        file=ROOT/(market+"_frozen_distributions.json.gz")
        hashes[market]=hashlib.sha256(file.read_bytes()).hexdigest()
        rows=json.loads(gzip.decompress(file.read_bytes()))[0]
        data[market]={r["distribution"]["provenance"]["event_id"]:r for r in rows}
        assert len(data[market])==len(rows)==1312
    assert data["margin"].keys()==data["total"].keys()
    pairs=[]
    for eid in sorted(data["margin"],key=lambda k:data["margin"][k]["start_time_utc"]):
        records=[data[k][eid] for k in data]
        for key in ("start_time_utc","block_id","result_source_sha256"):
            assert records[0][key]==records[1][key]
        laws=[r["distribution"] for r in records]
        for law in laws:
            prov=law["provenance"]
            assert not prov["market_input"] and prov["cutoff"]<records[0]["start_time_utc"]
            assert law["settlement"]=="FULL_GAME_OT_SO_PLUS_ONE"
        m,t=[law["provenance"]["mean_input"] for law in laws]
        delta,total,ot,so=simulate(m,t,SEED+int(eid.split(":")[1]),0.,0.)
        row=dict(id=eid,week=records[0]["block_id"],utc=records[0]["start_time_utc"],ot=ot,so=so)
        for k,r,d,s in zip(data,records,laws,[delta,total]):
            x,n=np.unique(s,return_counts=True)
            for arm,xx,p in [("ctrl",np.array(d["support"]),np.array(d["masses"])),("new",x,n/N)]:
                row.update({arm+"_"+k+"_"+j:float(val) for j,val in metrics(xx,p,r["observed"],k).items()})
        pairs.append(row)
    with open(OUT/"paired.csv","x") as f:
        w=csv.DictWriter(f,fieldnames=list(pairs[0]));w.writeheader();w.writerows(pairs)
    keys=[k[5:] for k in pairs[0] if k.startswith("ctrl_")]
    mat=lambda a:np.array([[r[a+"_"+k] for k in keys] for r in pairs])
    u,v=mat("ctrl"),mat("new")
    _,g=np.unique([r["week"] for r in pairs],return_inverse=True)
    b=len(set(g))
    weight=np.random.default_rng(SEED).multinomial(b,[1/b]*b,5000)
    sums=np.zeros((b,len(keys)))
    np.add.at(sums,g,v-u)
    lo,hi=np.quantile((weight@sums)/(weight@np.bincount(g))[:,None],[.025,.975],axis=0)
    stats={k:dict(control=a,shadow=c,delta=c-a,ci95=[l,h])
           for k,a,c,l,h in zip(keys,u.mean(0),v.mean(0),lo,hi)}
    return dict(**POLICY,n=len(pairs),seed=SEED,draws=N,hashes=hashes,week_blocks=b,
        paired_bootstrap=5000,log_floor=1e-12,metrics=stats,
        scope="Retrospective regular season, fixed empirical replay control. No historical GSAx. "
              "Fixed assumptions, synthetic thresholds. No causal or untouched qualification.")


def pregame(m,t,seed,start,home,away):
    """Adapter boundary for independently verified, date-bound goalie records."""
    for r in (home,away):
        if (r["confirmed"] is not True or r["verified"] is not True or
            not r["starter_id"] or not r["backup_id"] or r["starter_id"]==r["backup_id"]
            or r["gsax_goalie_id"]!=r["starter_id"] or not r["event_id"]
            or not r["team_id"] or r["start"]!=start):
            raise ValueError("goalie identity unavailable")
        for k in ["starter","backup","gsax"]:
            proof=r[k+"_receipt"]
            if hashlib.sha256(proof["raw"]).hexdigest()!=proof["sha256"]:
                raise ValueError("receipt digest")
            if not proof["url"].startswith("https://") or not (
                proof["source_utc"] <= proof["acquired_utc"] <= dt.datetime.now(dt.timezone.utc) < start):
                raise ValueError("goalie timing")
    if (home["event_id"]!=away["event_id"] or home["team_id"]==away["team_id"]
        or home["side"]!="home" or away["side"]!="away"):
        raise ValueError("fixture mismatch")
    return simulate(m,t,seed,home["gsax60"],away["gsax60"])


def schedule():
    """Never substitute projected pairings or zero adjustments for live inputs."""
    from zoneinfo import ZoneInfo
    stamp=lambda:dt.datetime.now(dt.timezone.utc)
    day="2026-12-17"
    report=dict(**POLICY,day=day,events=[],sources={})
    for label,url in [
            ("slate","https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard?dates=20261217&limit=100"),
            ("league","https://www.nhl.com/news/topic/projected-lineups/"),
            ("dailyfaceoff","https://www.dailyfaceoff.com/starting-goalies/"+day)]:
        r=report["sources"][label]=dict(url=url)
        try:
            with urllib.request.urlopen(url,timeout=8) as f:
                raw=f.read()
                when=stamp()
                if f.status!=200 or not f.url.startswith("https://"):
                    raise ValueError("bad source")
                r.update(retrieved=when.isoformat(),source_date=f.headers.get("Date"),
                         sha256=hashlib.sha256(raw).hexdigest(),final_url=f.url)
            if label=="slate":
                for event in json.loads(raw)["events"]:
                    c,=event["competitions"]
                    start=dt.datetime.fromisoformat(c["date"].replace("Z","+00:00"))
                    if str(start.astimezone(ZoneInfo("America/Los_Angeles")).date())!=day:
                        continue
                    teams={t["homeAway"]:t["team"]["abbreviation"] for t in c["competitors"]}
                    report["events"].append(dict(id=event["id"],start=c["date"],teams=teams,
                        state="HOLD" if when<start else "CLOSED",
                        missing=["verified starter and backup receipts", "pregame GSAx/60", "bound team intensities"]))
        except Exception as exc:
            r.update(error=type(exc).__name__,status=getattr(exc,"code",None))
    return report


if __name__=="__main__":
    hosted()
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"schedule.json").write_text(json.dumps(schedule(),indent=2))
    (OUT/"summary.json").write_text(json.dumps(backtest(),indent=2,allow_nan=False))
