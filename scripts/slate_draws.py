"""Separate historical research diagnostic. Never changes native fits or actions.

Market-blind ridge offense/defense with current-season regular finals only.
Resample existing joint final scores, tilting their probabilities to the
predicted center. Retains football key scores, NHL one-goal mass and real
OT tails without treating separate marginal draws as paired scores.
"""
import collections
import concurrent.futures
import datetime as dt
import gzip
import hashlib
import json
from pathlib import Path
import time
import urllib.request

import numpy as np

PATHS = dict(NFL="football/nfl", NBA="basketball/nba", NHL="hockey/nhl",
             CBB="basketball/mens-college-basketball", FBS="football/college-football",
             FCS="football/college-football", WNBA="basketball/wnba",
             MLB="baseball/mlb", MLS="soccer/usa.1")
GROUP = dict(CBB=50, FBS=80, FCS=81)
VERSION = "paired_espn_regular_scores.ridge_tilt.v1.shadow"
N = 150000


def now():
    return dt.datetime.now(dt.timezone.utc)


def stamp(t):
    return dt.datetime.fromisoformat(t.replace("Z", "+00:00"))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def packed(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def record(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(packed(obj))


def fetch(root, league, team, season):
    base = "https://site.api.espn.com/apis/site/v2/sports/" + PATHS[league] + "/teams"
    url = (base + f"/{team}/schedule?season={season}&seasontype=2" if team else
           base + "?limit=500" + ("&groups=" + str(GROUP[league]) if league in GROUP else ""))
    folder = root / "history" / league
    folder.mkdir(exist_ok=True, parents=True)
    target = folder / ((team or "league") + ".json.gz")
    meta = target.with_suffix(".receipt")
    if target.exists() and meta.exists():
        receipt = json.loads(meta.read_bytes())
        b = gzip.decompress(target.read_bytes())
        if receipt["url"] != url or sha(b) != receipt["sha256"]:
            raise ValueError("Cached history identity mismatch")
        return json.loads(b), receipt
    errors = []
    for retry in range(3):
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                b = response.read()
            obj = json.loads(b)
            if team:
                if str(obj["team"]["id"]) != team or int(obj["season"]["year"]) != season:
                    raise ValueError("Wrong team or season")
                if not isinstance(obj["events"],list):
                    raise ValueError("No events")
            else:
                if not obj["sports"][0]["leagues"][0]["teams"]:
                    raise ValueError("No teams")
            break
        except Exception as exc:
            errors.append(str(exc))
            if retry < 2:
                time.sleep(0.5 * (retry + 1))
    else:
        return None, dict(url=url, failed=errors)
    receipt = dict(url=url, sha256=sha(b), retrieved=now().isoformat(), retries=errors)
    with target.open("xb") as f:
        f.write(gzip.compress(b, mtime=0))
    record(meta, receipt)
    return obj, receipt


def season_for(league, start):
    d = stamp(start) - dt.timedelta(hours=8)
    if league in {"NBA", "NHL", "CBB"}:
        return d.year + int(d.month >= 8)
    if league in {"FBS", "FCS", "NFL"}:
        return d.year - int(d.month <= 2)
    return d.year


def teams_for(root, league, games):
    season = season_for(league, games[0]['start'])
    obj, receipt = fetch(root, league, None, season)
    members = {str(t['team']['id']) for t in obj['sports'][0]['leagues'][0]['teams']} if obj else set()
    if league == "CBB" and not 300 < len(members) < 430:
        raise ValueError("Unverified D-I identity scope")
    required = {str(g[key]) for g in games for key in ("hid","aid")}
    teams = (required & members if league == "CBB" else required)
    if league not in {"CBB","FBS","FCS"}:
        teams |= set(sorted(members)[:40])
    return season, members, sorted(teams), receipt


def clean(obj, receipt, season, excluded, cutoff):
    """Whitelist fields, including only already-completed regular season events."""
    stamp_seen = stamp(receipt["retrieved"])
    if stamp_seen > cutoff:
        raise ValueError("History acquired after as-of")
    out = {}
    for e in obj["events"]:
        if (str(e["id"]) in excluded or int(e["season"]["year"]) != season
                or int(e["seasonType"]["type"]) != 2 or stamp(e["date"]) >= stamp_seen):
            continue
        c = e["competitions"][0]
        status = c["status"]["type"]
        if status["name"] != "STATUS_FINAL" or status["completed"] is not True:
            continue
        sides = {side["homeAway"]: side for side in c["competitors"]}
        h, a = sides["home"], sides["away"]
        scores = [float(s["score"]["value"]) for s in (h, a)]
        if not all(s.is_integer() and 0 <= s < 1000 for s in scores):
            raise ValueError("Bad scores")
        out[str(e["id"])] = (str(h["id"]), str(a["id"]), int(scores[0]), int(scores[1]),
                             bool(c.get("neutralSite", False)), e["date"])
    return out


def fit(league, finals, members):
    def team(t):
        return "_OTHER" if league=="CBB" and t not in members else t
    finals = [r for r in finals if r[2]!=r[3] or league in {"NFL","MLS"}]
    if len(finals)<24:
        raise ValueError("Insufficient regular-season history")
    rows = [(team(h),team(a),s,t,b) for h,a,s,t,b,_ in finals]
    ix = {t:i for i,t in enumerate(sorted({t for r in rows for t in r[:2]}))}
    home = np.array([ix[r[0]] for r in rows])
    away = np.array([ix[r[1]] for r in rows])
    off = np.r_[home,away]
    opp = np.r_[away,home]
    size = np.bincount(off)
    pts = np.array([r[2:4] for r in rows],dtype=np.int16)
    y = pts.T.ravel().astype(float)
    court = np.array([0 if r[4] else .5 for r in rows])
    z = np.r_[court,-court]
    attack = np.zeros(len(ix))
    allow = attack.copy()
    hca = 0.
    for _ in range(60):
        avg = np.mean(y-attack[off]-allow[opp])
        hca = np.sum(z*(y-avg-attack[off]-allow[opp]))/(1+np.sum(z*z))
        residual = y-avg-hca*z
        attack = np.bincount(off, residual-allow[opp])/(size+5)
        allow = np.bincount(opp, residual-attack[off])/(size+5)

    def predict(g):
        h,a = team(g["hid"]),team(g["aid"])
        if h not in ix or a not in ix or h==a:
            raise ValueError("Missing distinct team history")
        i,j = ix[h],ix[a]
        bonus = 0 if g["neutral"] else hca/2
        mu = [avg+attack[i]+allow[j]+bonus, avg+attack[j]+allow[i]-bonus]
        pool = np.vstack([pts,pts[:,::-1]])
        if league == "CBB":
            oi = ix.get("_OTHER",-1)
            mask = ((np.r_[home,away]==oi)==(h=="_OTHER")) & ((np.r_[away,home]==oi)==(a=="_OTHER"))
            pool = pool[mask]
        if len(pool)<20:
            raise ValueError("Insufficient joint support")
        return mu,pool,[int(size[i]),int(size[j])],[s for s,t in zip(("home","away"),(h,a)) if t=="_OTHER"]
    return predict


def tilt(pool, center):
    """Finite paired support, bounded updates. Report actual draw means."""
    x = pool.astype(float)-center
    x /= np.maximum(1,x.std(axis=0))
    beta = np.zeros(2)
    for _ in range(16):
        l = x[:,0]*beta[0]+x[:,1]*beta[1]
        p = np.exp(l-l.max())
        p /= p.sum()
        m = (x*p[:,None]).sum(axis=0)
        if np.max(np.abs(m)) < 1e-7:
            break
        cov = (x-m).T @ ((x-m)*p[:,None])
        beta -= np.clip(np.linalg.solve(cov+.001*np.eye(2),m),-.35,.35)
    return p


def _sample_indices(p, seed, n):
    """Match NumPy's weighted choice exactly, using a coarse inverse CDF as a lower bound."""
    rng = np.random.default_rng(seed)
    if (n < 50000 or len(p) > 16384 or p.dtype != np.float64 or p.ndim != 1
            or not np.all(p >= 0) or abs(p.sum() - 1) > 1e-10):
        return rng.choice(len(p), size=n, p=p)
    cdf = p.cumsum()
    cdf /= cdf[-1]
    # Power-of-two scaling keeps the lower edge exact. Search again wherever
    # the uniform crossed one or more CDF boundaries inside its bucket.
    bins = 1 << min(16, max(12, (len(p) * 16 - 1).bit_length()))
    lower = cdf.searchsorted(np.arange(bins) / bins, side="right")
    u = rng.random(n)
    indices = lower[(u * bins).astype(np.intp)]
    crossed = u >= cdf[indices]
    indices[crossed] = cdf.searchsorted(u[crossed], side="right")
    return indices


def simulate(g, predict, digest, root):
    if g['league'] in ('FBS','FCS'):
        raise ValueError('CFB_HISTORY_OFFLINE_ONLY')
    identity = {k:g[k] for k in ('id','league','start','neutral','hid','aid')}
    if not g["id"].isdigit() or type(g["neutral"]) is not bool:
        raise ValueError("Invalid event identity")
    mu,pool,n,pooled = predict(g)
    p = tilt(pool,mu)
    seed = int(sha(packed([identity,digest,VERSION,N]))[:16],16)
    idx = _sample_indices(p, seed, N)
    home,away = pool.take(idx, axis=0).T
    filename = f"paired/{g['id']}.npz"
    out = root/filename
    out.parent.mkdir(exist_ok=True,parents=True)
    with out.open("xb") as f:
        np.savez_compressed(f,home=home,away=away)
    created = now()
    note = (f"Research only. ESPN regular finals incl. OT where applicable. "
            f"Home/away sample {n[0]}/{n[1]}. Empirical score pairs, no lineup adjustment.")
    if pooled:
        note += " Pooled non-roster CBB history for " + ", ".join(pooled) + ", no team-specific rating."
    info = dict(model=VERSION,created=created.isoformat(),notes=note,draws=filename,
                seed=seed,history_sha256=digest,sha256=sha(out.read_bytes()),n=N,
                target=mu,actual_mean=[float(home.mean()),float(away.mean())],
                pool_size=len(pool),effective_pairs=float(1/(p@p)),pooled=bool(pooled),pooled_sides=pooled,margin_mean=float(home.mean()-away.mean()),
                prior_to_start=created<stamp(g["start"]),identity=identity)
    record(out.with_suffix(".json"),info)
    return info


def _simulate_slate(slate, predict, digest, root, cutoff):
    """Parallelize independent compression, preserving input order and per-event errors."""
    def run(g):
        try:
            if cutoff >= stamp(g["start"]):
                raise ValueError("History cutoff after scheduled start")
            return simulate(g, predict, digest, root), None
        except Exception as exc:
            return None, str(exc)

    # Never race two writers for the same archive, including int/string aliases.
    workers = min(4, len(slate))
    if workers < 2 or len({str(g['id']) for g in slate}) != len(slate):
        return list(map(run, slate))
    with concurrent.futures.ThreadPoolExecutor(workers) as ex:
        return list(ex.map(run, slate))


def generate(games, root:Path):
    grouped = collections.defaultdict(list)
    for g in games:
        grouped[g["league"]].append(g)
    excluded = {g["id"] for g in games}
    results, errors = {}, {}
    for league, slate in grouped.items():
        if league in ("FBS", "FCS"):
            errors.update({g["id"]: "CFB_HISTORY_OFFLINE_ONLY" for g in slate})
            continue
        try:
            season, members, teams, roster = teams_for(root, league, slate)
            with concurrent.futures.ThreadPoolExecutor(9) as ex:
                data = list(ex.map(lambda t:fetch(root,league,t,season),teams))
            cutoff = now()
            history, sources = {}, {}
            for t,(obj,receipt) in zip(teams,data):
                sources[t] = receipt
                if obj is None:
                    continue
                records = clean(obj,receipt,season,excluded,cutoff)
                for k,v in records.items():
                    if history.setdefault(k,v)!=v:
                        raise ValueError(f"Conflicting history {k}")
            accepted = dict(league=league,season=season,history=history,teams=sorted(members))
            digest = sha(packed(accepted))
            record(root/"paired"/(league+".json"),dict(accepted=accepted,sha256=digest,
                   cutoff=cutoff.isoformat(),sources=sources,roster=roster,numpy=np.__version__,
                   code_sha256=sha(Path(__file__).read_bytes())))
            predict = fit(league,[history[k] for k in sorted(history)],members)
            outcomes = _simulate_slate(slate, predict, digest, root, cutoff)
            for g, (result, error) in zip(slate, outcomes):
                if error is None:
                    results[g["id"]] = result
                else:
                    errors[g["id"]] = error
        except Exception as exc:
            errors.update({g['id']:str(exc) for g in slate})
    record(root/"paired"/"errors.json",errors)
    return results


if __name__ == "__main__":
    import sys
    root = Path(sys.argv[1])
    games = json.loads((root/"slate.json").read_bytes())
    results = generate(games,root)
    record(root/"fallback.json",results)
    print(len(results),len(games))
