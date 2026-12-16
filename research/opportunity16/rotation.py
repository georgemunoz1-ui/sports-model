"""Hosted-only, held scenario study. All forecasts condition on recording minutes."""
import csv
import json
import os
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import nba_props as base

MODEL = "nba.rotation.scenario.v1"
SCENARIOS = {"out": 0., "doubtful": .2, "questionable": .5, "probable": .85,
             "available": 1., "suspended": 0., "inactive": 0.}
COLUMNS = ("event team player_id player market line baseline adjusted over status reason "
           "availability report_et baseline_over baseline_min adjusted_reg_min "
           "draws q10 q50 q90 tip_utc generated_utc").split()


def key(name, short=False):
    words = re.findall("[a-z0-9]+", unicodedata.normalize("NFKD", name.casefold())
                       .encode("ascii", "ignore").decode())
    if short and words and words[-1] in {"jr", "sr", "ii", "iii", "iv", "v"}:
        words.pop()
    return "".join(words)


def match(names, report):
    found, rejected = defaultdict(list), []
    for r in report:
        if not r["player"]:
            continue
        for short in (False, True):
            k = key(r["player"], short)
            ids = [p for p, name in names.items() if k and key(name, short) == k]
            if ids:
                break
        if len(ids) != 1 or r["status"].strip().lower() not in SCENARIOS:
            rejected.append(r["player"])
        else:
            found[ids[0]].append(r["status"].strip().title())
    result = {}
    for pid, vals in found.items():
        if len(set(vals)) == 1:
            result[pid] = vals[0]
        else:
            rejected.append(names[pid])
            result[pid] = "Conflict"
    return result, rejected


def rng(token):
    return np.random.default_rng(int(base.digest(token.encode())[:12], 16))


def rotation(hist, prev, tid, gid, states, off):
    # Build for every prior player, including players who later DNP or lack
    # scored rows. Neither target appearance nor target minutes enter here.
    ids = sorted(hist)
    sampled, active, chances = [], [], []
    for pid in ids:
        h = hist[pid]
        mins = np.array([r[2] for r in h])
        w = np.full(len(h), .5/len(h))
        n = min(len(h), 5)
        w[-n:] += .5/n
        token = f"|{tid}|{gid}|{pid}"
        # Keep the original resampled minutes aligned with its box counts.
        sampled.append(mins[rng(base.MODEL+token).choice(len(h), base.N, p=w)])
        seen = {r[0] for r in h}
        proxy = (len(seen.intersection(prev[-5:])) + 2*len(h)/len(prev))/7
        chance = SCENARIOS.get(states.get(pid, "").lower(), proxy)
        if pid in off:
            chance = 0.
        active.append(rng(MODEL+token).random(base.N) < chance)
        chances.append(chance)
    sampled = np.array(sampled)
    raw = sampled*np.array(active)
    # Scale crowded draws down. Fill vacancies proportionally with bounded
    # gains, leaving overflow for unobserved call-ups or deeper bench.
    scale = np.minimum(1.35, 240/np.maximum(1, raw.sum(axis=0)))
    reg = np.minimum(np.minimum(raw*scale, raw+6), 48)
    reserve = np.maximum(0, 240-reg.sum(axis=0))
    base.require(np.allclose(reg.sum(axis=0)+reserve, 240, rtol=0, atol=1e-8),
                 "rotation imbalance")
    return ids, sampled, reg, reserve, chances


def transform(draws, ratio, token):
    gen = rng(MODEL+"|counts|"+token)
    parts = draws[:, :4].copy()
    parts[:, 0] -= 3*parts[:, 3]
    v = gen.binomial(parts, np.minimum(1, ratio[:, None]))
    v += gen.poisson(parts*np.maximum(0, ratio[:, None]-1))
    v[:, 0] += 3*v[:, 3]
    return base.markets(v)


def summarize(tests):
    for m in base.MARKETS:
        rows = [r for r in tests if r["market"] == m]
        if not rows:
            continue
        n = len(rows)
        b, a, mb, ma = np.mean([[r[k] for k in
            ("baseline_brier","adjusted_brier","baseline_ae","adjusted_ae")]
            for r in rows], axis=0)
        scores = defaultdict(float)
        for r in rows:
            scores[r["event"]] += r["adjusted_brier"]-r["baseline_brier"]-(a-b)
        g = len(scores)
        se = np.sqrt(g/(g-1)*sum(x*x for x in scores.values()))/n if g > 1 else ""
        yield [n,m,g,b,a,mb,ma,a-b,se,"HOLD prior participation proxy only"]


def run(out: Path, scenario=None):
    source = out
    if scenario:
        out = source/("curry_"+scenario)
        out.mkdir()
    base.require(os.getenv("GITHUB_ACTIONS") == "true", "hosted workflow only")
    start = base.now()
    folder = out/"rotation_samples"
    folder.mkdir()
    def read(file):
        with (source/file).open(newline="") as f:
            return list(csv.DictReader(f))

    history, reports, excluded = defaultdict(dict), defaultdict(list), defaultdict(set)
    for r in read("history.csv"):
        history[r["team_id"],r["event"]][r["player_id"]] = (
            r["tip"],r["name"],*[int(r[k]) for k in ("min","pts","reb","ast","threes")])
    for r in read("injuries.csv"):
        reports[r["team"]].append(r)
    for r in read("exclusions.csv"):
        if r["reason"] == "absent from current team roster":
            excluded[r["team_id"],r["event"]].add(r["player_id"])

    estimates, tests, budgets, audit = [], [], [], []
    for live, filename in [(True,"rows.csv"),(False,"folds.csv")]:
        groups = defaultdict(list)
        for r in read(filename):
            groups[r["team_id"],r["event"].split(":")[-1]].append(r)
        for (tid,gid), rows in groups.items():
            if scenario and (not live or gid!="401910120" or rows[0]["team"]!="GS"):
                continue
            first = rows[0]
            team, tip = first["team"], base.dt(first["tip_utc"])
            prior = sorted((base.dt(next(iter(box.values()))[0]),g)
                           for (t,g),box in history.items() if t == tid
                           and base.dt(next(iter(box.values()))[0]) < tip)[-18:]
            base.require(prior and prior[-1][0]+timedelta(hours=6)<tip, "timing")
            prev, hist = [g for _,g in prior], defaultdict(list)
            for g in prev:
                for pid, values in history[tid,g].items():
                    hist[pid].append((g,*values[1:]))
            pool = np.sum([h[2:] for lines in hist.values() for h in lines], axis=0)
            names = {p:h[-1][1] for p,h in hist.items()}
            indexed = defaultdict(dict)
            for r in rows:
                indexed[r["player_id"]][r["market"]] = r
                if live:
                    names[r["player_id"]] = r["player"]
            report = reports.get(team,[]) if live else []
            stamp = ""
            label = "prior participation proxy"
            if live:
                label = "missing report | prior participation proxy"
                stamps = {r.get("report_et","") for r in report}
                if len(stamps)==1 and all(r["player"] for r in report):
                    stamp = next(iter(stamps))
                    try:
                        issued = datetime.strptime(stamp,"%Y-%m-%d %H:%M").replace(
                            tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
                        if timedelta(0) <= start-issued <= timedelta(hours=24) and issued < tip:
                            label = "report scenarios | prior proxy for unlisted"
                        else:
                            report = []
                            label = "stale or invalid report | prior participation proxy"
                    except ValueError:
                        report = []
                else:
                    report = []
            states, unmatched = match(names, report)
            if live and report:
                base.require(all(x["event"]==first["event"] for x in report),"wrong game")
            if scenario:
                base.require(names.get("3975")=="Stephen Curry" and "3975" in indexed and states.get("3975")=="Questionable","Curry status changed")
                states["3975"]="Available" if scenario=="in" else "Out"
                label+=" | hypothetical Curry "+scenario
            if unmatched:
                label += " | incomplete match"
            off = excluded[tid,gid] if live else set()
            ids, sampled, reg, reserve, chances = rotation(hist,prev,tid,gid,states,off)
            # Preserve prior OT exposure separately from the regulation budget.
            totals = [sum(x[2] for x in history[tid,g].values()) for g in prev]
            ot = 1+25*np.maximum(0,np.rint((np.array(totals)-240)/25)).mean()/240
            budgets.append([first["event"],team,live,label,stamp,"|".join(unmatched),
                            reg.sum(axis=0).mean(),reserve.mean(),reserve.max(),ot])
            if live:
                np.savez_compressed(folder/f"{gid}_{tid}_budget.npz", ids=np.array(ids),
                                    regulation=reg,reserve=reserve)
            for i,pid in enumerate(ids):
                active = reg[i]>0
                status = "Off roster" if pid in off else states.get(pid,"Unlisted")
                audit.append([first["event"],team,live,pid,names[pid],status,chances[i],
                              reg[i].mean(),int(active.sum()),label])
                if pid not in indexed:
                    continue
                markets = indexed[pid]
                h = hist[pid]
                seed, lines, minutes, draws, digest = base.simulate(tid,gid,pid,h,pool)
                base.require(set(markets)==set(base.MARKETS) and
                    all(r["draw_sha256"]==digest and r["history_events"]=="|".join(
                        x[0] for x in h) for r in markets.values()),"baseline replay mismatch")
                adjusted = transform(draws,reg[i]*ot/sampled[i],f"{tid}|{gid}|{pid}")
                valid = adjusted[active]
                generated = base.now()
                reason = label+" | conditional positive minutes"
                if not len(valid) or status=="Conflict" or (live and generated>=tip):
                    reason += " | suppressed "+("started" if generated>=tip and live else status)
                    valid = adjusted[:0]
                elif live:
                    np.savez_compressed(folder/f"{gid}_{pid}.npz",counts=valid.astype("<i4"),
                                        index=np.flatnonzero(active))
                if len(valid):
                    quant = np.quantile(valid,[.1,.5,.9],axis=0,method="inverted_cdf")
                for j,m in enumerate(base.MARKETS):
                    r = markets[m]
                    base.require(float(r["line"])==lines[j],"line mismatch")
                    item = dict(event=r["event"],team=team,player_id=pid,player=r["player"],
                        market=m,line=lines[j],baseline=float(r["mean"]),baseline_over=float(r["over"]),
                        baseline_min=minutes,status="HOLD",reason=reason,availability=status,
                        report_et=stamp,draws=len(valid),tip_utc=r["tip_utc"],
                        generated_utc=generated.isoformat())
                    if len(valid):
                        mu = valid[:,j].mean()
                        prob = (valid[:,j]>lines[j]).mean()
                        item.update(adjusted=mu,over=prob,adjusted_reg_min=reg[i,active].mean(),
                                    q10=quant[0,j],q50=quant[1,j],q90=quant[2,j])
                    if live:
                        estimates.append(item)
                    else:
                        base.require(len(valid)>0,"no proxy support")
                        obs = float(r["observed"])
                        tests.append(dict(item,observed=obs,baseline_brier=float(r["brier"]),
                            adjusted_brier=(prob-int(obs>lines[j]))**2,
                            baseline_ae=abs(item["baseline"]-obs),adjusted_ae=abs(mu-obs)))

    if scenario:
        base.require(bool(estimates),"missing scenario")
        base.write(out/"adjusted.csv",COLUMNS,estimates)
        base.write(out/"minutes.csv",("event team live player_id player availability scenario_weight unconditional_reg_min active_draws source").split(),audit)
        return
    base.write(out/"adjusted.csv",COLUMNS,estimates)
    base.write(out/"rotation_folds.csv",COLUMNS+[
        "observed","baseline_brier","adjusted_brier","baseline_ae","adjusted_ae"],tests)
    base.write(out/"paired.csv",("n market games baseline_brier adjusted_brier baseline_mae "
        "adjusted_mae delta_brier game_cluster_se status").split(),summarize(tests))
    base.write(out/"rotation_budget.csv",("event team live source report_et unmatched "
        "named_mean reserve_mean reserve_max overtime_multiplier").split(),budgets)
    base.write(out/"rotation_players.csv",("event team live player_id player availability "
        "scenario_weight unconditional_reg_min active_draws source").split(),audit)
    meta = dict(model=MODEL,publication="HOLD",wagering="OFF",started=start.isoformat(),
        completed=base.now().isoformat(),rows=len(estimates),paired=len(tests),
        scenarios=SCENARIOS,draws=base.N,code=base.digest(Path(__file__).read_bytes()),
        limitations="Independent availability weights are scenario assumptions. Unlisted use "
        "last five plus two prior appearance-rate pseudo-games. No usage, positional or matchup "
        "response. Historical proxy only, revised logs, no archived status validation. "
        "Game-cluster SE for paired Brier change only. Synthetic lines, conditional appearances.",
        files={str(f.relative_to(out)):base.digest(f.read_bytes()) for f in
               [*out.glob("*.csv"),*folder.glob("*.npz")]})
    (out/"rotation_manifest.json").write_text(json.dumps(meta,indent=2))
    return meta
