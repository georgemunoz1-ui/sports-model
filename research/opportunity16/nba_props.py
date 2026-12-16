"""Held NBA research, 16 December 2026. Run only in the hosted workflow."""
import csv
import hashlib
import json
import os
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"
MARKETS = ("PTS", "REB", "AST", "3PM", "PRA", "PR", "PA", "RA")
N = 10000
MODEL = "nba.conditional.joint_bootstrap.20261216.v1"
PT = ZoneInfo("America/Los_Angeles")
FIELDS = ("event team player_id player market n_history mean q10 q50 q90 line over push under "
          "limitations team_id tip_utc generated_utc seed draws minutes_mean roster_status "
          "history_sha256 draw_sha256 history_events").split()


def now():
    return datetime.now(timezone.utc)


def dt(s):
    return datetime.fromisoformat(s).astimezone(timezone.utc)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def write(path, fields, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(r if isinstance(r,dict) else dict(zip(fields,r,strict=True)) for r in rows)


def parse_box(data, event, tip, teams):
    c = data["header"]["competitions"][0]
    require(str(c["id"]) == event and dt(c["date"]) == tip and
            c["status"]["type"]["completed"], "unconfirmed final or identity")
    box = {}
    for team in data["boxscore"]["players"]:
        tid = str(team["team"]["id"])
        require(tid in teams and tid not in box, "box team mismatch")
        box[tid] = players = {}
        stat = team["statistics"][0]
        for row in stat["athletes"]:
            if row["didNotPlay"]:
                continue
            s = dict(zip(stat["labels"], row["stats"], strict=True))
            a = row["athlete"]
            pid = str(a["id"])
            if s["MIN"] == "--":
                require(row.get("starter") is False and all(value in ("0","0-0") for col,value in s.items() if col != "MIN"), "ambiguous unrecorded minutes")
                # No positive minutes recorded. Never convert this row to a scored appearance.
                continue
            mins = int(s["MIN"])
            if mins == 0:
                continue
            pts, reb, ast = (int(s[k]) for k in ("PTS", "REB", "AST"))
            made = int(s["3PT"].split("-")[0])
            require(pid not in players and pid.isdigit() and mins > 0 and
                    min(pts - 3*made, made, reb, ast) >= 0, "invalid player observations")
            players[pid] = (a["displayName"], mins, pts, reb, ast, made)
        require(len(players) >= 5 and sum(r[1] for r in players.values()) >= 225,
                "incomplete minutes")
    require(set(box) == teams, "incomplete team coverage")
    return box


def markets(v):
    p, r, a, t = v.T
    return np.column_stack((p, r, a, t, p+r+a, p+r, p+a, r+a))


def simulate(tid, event, pid, hist, pool):
    """Joint resample of a player's minutes and box line, including overtime.
    Blend recent workload with season role and shrink rates by 30 team-player
    minutes. Thin component counts or add Poisson increments to center draws.
    """
    seed = int(digest(f"{MODEL}|{tid}|{event}|{pid}".encode())[:12], 16)
    rng = np.random.Generator(np.random.PCG64(seed))
    x = np.array([h[2:] for h in hist], dtype=int)
    lines = np.floor(markets(x[:, 1:]).mean(axis=0)) + .5
    weights = np.full(len(x), .5/len(x))
    weights[-5:] += .1
    center = weights @ x
    target = center[0] * (x[:, 1:].sum(axis=0) + 30*pool[1:]/pool[0]) / (x[:, 0].sum()+30)
    sample = x[rng.choice(len(x), N, p=weights)]
    # Separate points from made threes so simulated points always cover 3PM.
    sample[:, 1] -= 3*sample[:, 4]
    center[1] -= 3*center[4]
    target[0] -= 3*target[3]
    keep = np.minimum(1, target / np.maximum(center[1:], 1e-10))
    extra = np.maximum(0, target-center[1:])
    counts = rng.binomial(sample[:, 1:], keep) + rng.poisson(
        extra * sample[:, :1] / center[0])
    counts[:, 0] += 3*counts[:, 3]
    draws = markets(counts)
    encoded = np.column_stack((sample[:, 0], draws)).astype("<i4").tobytes()
    return seed, lines, sample[:, 0].mean(), draws, digest(encoded)


def run(out: Path):
    require(os.environ.get("GITHUB_ACTIONS") == "true", "hosted workflow only")
    out.mkdir(parents=True, exist_ok=True)
    (out/'samples').mkdir()
    start = now()
    receipts, exclusions, forecasts, tests, logs = [], [], [], [], []
    metrics = defaultdict(list)

    def fetch(key):
        for attempt in range(3):
            try:
                with urlopen(Request(BASE+key, headers={"User-Agent": "NBAResearch/1.0"}),
                             timeout=15) as response:
                    raw = response.read()
                    receipts.append(dict(url=BASE+key, utc=now().isoformat(),
                                         server_date=response.headers.get("Date"),
                                         sha256=digest(raw), size=len(raw)))
                return json.loads(raw)
            except Exception as err:
                if attempt == 2:
                    receipts.append(dict(url=BASE+key, utc=now().isoformat(), error=str(err)))
                    return {}
                time.sleep(2**attempt)

    def batch(keys, transform):
        with ThreadPoolExecutor(max_workers=5) as executor:
            return dict(zip(keys, executor.map(transform, keys)))

    def exclude(tid, eid, why, pid=""):
        exclusions.append(dict(team_id=tid, event=eid, player_id=pid, reason=str(why)))

    def teams(c):
        return {str(x["team"]["id"]) for x in c["competitors"]}

    board = fetch("scoreboard?dates=20261216")
    slate, schedules, history, identities = {}, {}, {}, {}
    for game in board.get("events", []):
        eid, tip = str(game["id"]), dt(game["date"])
        if (tip.astimezone(PT).date().isoformat() != "2026-12-16" or
                game["season"]["year"] != 2027 or game["season"]["type"] != 2 or
                game["status"]["type"]["name"] != "STATUS_SCHEDULED" or tip <= start):
            exclude("", eid, "outside pregame window")
            continue
        comp = game["competitions"][0]
        for side in comp["competitors"]:
            tid = str(side["team"]["id"])
            require(tid not in slate and tid.isdigit() and eid.isdigit(), "duplicate or invalid id")
            slate[tid] = (eid, tip, side["team"]["abbreviation"], teams(comp))
    schedules = batch(sorted(slate), lambda t: fetch(f"teams/{t}/schedule?season=2027"))
    for tid, sched in schedules.items():
        eid, tip, _, pair = slate[tid]
        try:
            require(str(sched["team"]["id"]) == tid and sched["season"]["year"] == 2027,
                    "schedule identity")
            prior, matched = [], False
            for g in sched["events"]:
                c = g["competitions"][0]
                gid, when = str(g["id"]), dt(g["date"])
                if gid == eid:
                    matched = when == tip and teams(c) == pair and c["status"]["type"]["state"] == "pre"
                if (when >= start or not c["status"]["type"]["completed"] or
                        str(g["seasonType"]["id"]) != "2"):
                    continue
                require(tid in teams(c) and gid.isdigit(), "prior team mismatch")
                require(identities.setdefault(gid, (when, teams(c))) == (when, teams(c)),
                        "inconsistent historical game")
                prior.append((when, gid))
            require(matched and len(set(prior)) == len(prior) and len(prior) >= 12,
                    "unmatched schedule or short history")
            history[tid] = sorted(prior)[-22:]
        except Exception as err:
            exclude(tid, eid, err)

    def get_box(gid):
        try:
            return parse_box(fetch("summary?event="+gid), gid, *identities[gid])
        except Exception as err:
            exclude("", gid, err)
            return {}

    boxes = batch(sorted({g for games in history.values() for _, g in games}), get_box)
    rosters = batch(sorted(history), lambda t: fetch(f"teams/{t}/roster"))
    for tid, games in history.items():
        eid, tip, abbr, _ = slate[tid]
        roster = {}
        try:
            r = rosters[tid]
            require(str(r["team"]["id"]) == tid and r["season"]["year"] == 2027, "roster identity")
            roster = {str(a["id"]): a for a in r["athletes"]}
            require(len(roster) == len(r["athletes"]) >= 5, "invalid roster")
        except Exception as err:
            exclude(tid, eid, err)
            roster = {}
        for when, gid in games:
            for pid, row in boxes[gid].get(tid, {}).items():
                logs.append([gid, when.isoformat(), tid, pid, *row])
        # Each fold sees only the preceding 18 scheduled finals. The target's
        # participation and outcomes are joined only after its draws are fixed.
        for i in range(len(games)-4, len(games)+1):
            live = i == len(games)
            when, gid = (tip, eid) if live else games[i]
            if live and (not roster or now() >= tip):
                exclude(tid, gid, "no valid pregame roster/window")
                continue
            prev = games[max(0, i-18):i]
            if any(tid not in boxes[g] or d+timedelta(hours=6) >= when for d, g in prev):
                exclude(tid, gid, "missing prior final or insufficient time separation")
                continue
            histories = defaultdict(list)
            recent = set()
            for _, g in prev:
                for pid, row in boxes[g][tid].items():
                    histories[pid].append((g, *row))
                    if g in {v for _, v in prev[-3:]}:
                        recent.add(pid)
            pool = np.sum([row[2:] for h in histories.values() for row in h], axis=0)
            for pid, h in sorted(histories.items()):
                if len(h) < 8 or pid not in recent or np.mean([x[2] for x in h]) < 12:
                    exclude(tid, gid, "requires 8 appearances, 12 mean minutes and played in last 3", pid)
                    continue
                if live and pid not in roster:
                    exclude(tid, gid, "absent from current team roster", pid)
                    continue
                seed, lines, minutes, draws, draw_hash = simulate(tid, gid, pid, h, pool)
                generated = now()
                if live and generated >= tip:
                    exclude(tid, gid, "started during simulation", pid)
                    continue
                if live:
                    require(pid.isdigit(), 'player identity')
                    np.savez_compressed(out/'samples'/f'{gid}_{pid}.npz', counts=draws.astype('<i4'))
                actual = None
                if not live:
                    if tid not in boxes[gid]:
                        exclude(tid, gid, "ungraded target box unavailable", pid)
                        continue
                    if pid not in boxes[gid][tid]:
                        exclude(tid, gid, "void: absent or no positive recorded minute", pid)
                        continue
                    actual = markets(np.array([boxes[gid][tid][pid][2:]]))[0]
                limits = ("HOLD research only | conditional on positive recorded MIN incl OT | "
                          "availability, opponent and lineup unmodeled | synthetic half-line")
                name = roster[pid]["displayName"] if live else h[-1][1]
                status = roster[pid].get("status", {}).get("name", "unknown") if live else "historical"
                qs = np.quantile(draws, [.1,.5,.9], axis=0, method="inverted_cdf")
                state_hash = digest(json.dumps([h, pool.tolist()]).encode())
                for j, market in enumerate(MARKETS):
                    v, line = draws[:, j], lines[j]
                    p = float(np.mean(v > line))
                    row = dict(zip(FIELDS, ["NBA:"+gid, abbr, pid, name, market, len(h),
                               v.mean(), *qs[:, j], line, p, 0, 1-p, limits, tid,
                               when.isoformat(), generated.isoformat(), seed, N, minutes, status,
                               state_hash, draw_hash, "|".join(x[0] for x in h)], strict=True))
                    if live:
                        forecasts.append(row)
                    else:
                        y = int(actual[j] > line)
                        loss = (p-y)**2
                        tests.append(dict(row, observed=actual[j], outcome_over=y, brier=loss))
                        metrics[market].append((gid, loss, abs(v.mean()-actual[j]),
                                                int(qs[0,j] <= actual[j] <= qs[2,j]), p, y))
    summary = []
    for m, values in metrics.items():
        gids, b, ae, cov, prob, obs = zip(*values)
        summary.append([m, len(values), len(set(gids)), np.mean(b), .25, np.mean(ae),
                        np.mean(cov), np.mean(prob), np.mean(obs), "HOLD retrospective only"])
    write(out/"rows.csv", FIELDS, forecasts)
    write(out/"folds.csv", FIELDS+["observed","outcome_over","brier"], tests)
    write(out/"backtest.csv", "market n events brier brier_constant_half mae coverage80 mean_over observed_over status".split(), summary)
    write(out/"exclusions.csv", "team_id event player_id reason".split(), exclusions)
    with (out/"history.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow("event tip team_id player_id name min pts reb ast threes".split())
        w.writerows(logs)
    (out/"sources.json").write_text(json.dumps(sorted(receipts,key=lambda x:x["url"]),indent=2))
    covered = sorted({r["team_id"] for r in forecasts})
    meta = dict(model=MODEL, code_sha256=digest(Path(__file__).read_bytes()), started=start.isoformat(),
                completed=now().isoformat(), expected_events=13, covered_teams=covered,
                covered_events=sorted({r["event"] for r in forecasts}), rows=len(forecasts),
                execution="complete" if len(covered)==26 else ("partial" if covered else "blocked"),
                validation="retrospective only; revised public logs, no original as-of snapshots; "
                           "4 team folds, current roster filter omitted historically, correlated rows",
                publication="HOLD", wagering="OFF", numpy=np.__version__, rng="PCG64", draws=N,
                encoding=["little-endian int32 C order", "MIN", *MARKETS],
                synthetic_line="floor(prior appearance mean)+0.5; full game including OT",
                files={f.name:digest(f.read_bytes()) for f in out.iterdir()
                       if f.is_file() and f.name!="nba_manifest.json"})
    (out/"nba_manifest.json").write_text(json.dumps(meta,indent=2))
    return meta
