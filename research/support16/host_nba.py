"""Hosted-only, held NBA research replay. Public ESPN schedules, no price inputs."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from fractions import Fraction as Q
from hashlib import sha256
import json
from math import lcm
import os
from pathlib import Path
import ssl
import struct
from urllib.request import build_opener, HTTPRedirectHandler, HTTPSHandler, Request
from time import sleep

import nba

DAY = date(2026, 12, 16)
BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
RATIO = Q(1, 10)
EXPECTED = {str(i) for i in range(401910117, 401910130)}


def check(cond, issue):
    if not cond:
        raise ValueError(issue)


def now():
    return datetime.now(timezone.utc)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect refused")


def fetch(team, box=None):
    path = (f"/teams/{team}/schedule?season=2027&seasontype=2" if team
            else "/scoreboard?dates=20261216&limit=1000")
    url = BASE + ("/summary?event="+box if box else path)
    opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
    for attempt in range(3):
        try:
            requested = now()
            with opener.open(Request(url, headers={"Accept": "application/json"}), timeout=12) as r:
                check(r.status == 200 and r.geturl() == url and
                      r.headers.get_content_type() == "application/json", "source")
                raw = r.read(8_000_001)
                captured = now()
                check(len(raw) <= 8_000_000, "size")
                receipt = dict(url=url, sha256=sha256(raw).hexdigest(), http_date=r.headers.get("Date"),
                               requested=requested.isoformat(), captured=captured.isoformat())
                return json.loads(raw), receipt
        except (OSError, json.JSONDecodeError):
            if attempt == 2:
                raise
            sleep(1+attempt)


def identity(e):
    key = str(e["id"])
    c, = e["competitions"]
    at = nba._instant(e["date"])
    check(key.isdigit() and str(c["id"]) == key and nba._instant(c["date"]) == at
          and e["season"]["year"] == 2027 and e.get("seasonType", e["season"])["type"] == 2,
          "fixture or season binding")
    sides = {x["homeAway"]: x for x in c["competitors"]}
    check(len(c["competitors"]) == 2 and set(sides) == {"home", "away"}, "sides")
    h, a = (str(sides[s]["team"]["id"]) for s in ("home", "away"))
    check(h != a and h.isdigit() and a.isdigit(), "team identity")
    return key, (at, h, a), c["status"]["type"], sides


def fixtures(data):
    games = {}
    for e in data["events"]:
        key, ref, status, _ = identity(e)
        if ref[0].astimezone(nba.PT).date() != DAY:
            continue
        check(key not in games and status["name"] == "STATUS_SCHEDULED"
              and status["completed"] is False and e["competitions"][0]["neutralSite"] is False,
              "target status or identity")
        games[key] = ref
    check(set(games) == EXPECTED and len({t for _, h, a in games.values() for t in (h, a)}) == 26,
          "target inventory")
    return games


def previous(team, data, receipt, games, signed):
    check(str(data["team"]["id"]) == team and data["requestedSeason"]["year"] == 2027
          and data["requestedSeason"]["type"] == 2, "schedule scope")
    finals, seen = {}, set()
    for e in data["events"]:
        key, ref, status, sides = identity(e)
        at, h, a = ref
        check(team in (h, a) and key not in seen, "team history identity")
        seen.add(key)
        if key in games:
            check(ref == games[key] and status["completed"] is False
                  and status["name"] == "STATUS_SCHEDULED", "schedule disagreement")
        if at.astimezone(nba.PT).date() >= DAY:
            continue
        check(at < nba._instant(receipt["captured"]) and status["completed"] is True
              and status["name"] == "STATUS_FINAL", "prior game unresolved")
        points = tuple(sides[s]["score"]["value"] for s in ("home", "away"))
        check(all(type(v) in (int, float) and 0 <= v <= 500 and int(v) == v for v in points)
              and points[0] != points[1], "final score")
        scores = tuple(map(int, points))
        signed[key][team] = (ref, scores)
        finals[(at.isoformat(), key)] = scores if team == h else scores[::-1]
    check(all(key in seen for key, (_, h, a) in games.items() if team in (h, a)),
          "fixture missing from team schedule")
    return finals


def support(home, away, histories, legacy):
    windows, lineage = [], {}
    for team in (home, away):
        scores = histories[team]
        keys = sorted(k for k in scores if not legacy or nba._instant(k[0]).date() < DAY)
        check(len(keys) >= 15, "incomplete window")
        lineage[team] = tuple(keys[-15:])
        for n in (5, 10, 15):
            windows.append([scores[k] if team == home else scores[k][::-1] for k in keys[-n:]])
    size = lcm(*map(len, windows))
    pairs = [pair for w in windows for pair in w*(size//len(w))]
    check(len(pairs) == 180, "support length")
    return pairs, lineage


def support_hash(pairs):
    return sha256(b"".join(struct.pack("<ii", *p) for p in pairs)).hexdigest()


def grid(law, pairs):
    # Exact integer convolution for ratio 1/10. For a center with |margin|=d and
    # lower score b, the two factors have denominators (11*10^d-9) / 9
    # and (11*10^b-1) / 9 after the numerator is multiplied by 10^d and 10^b.
    # Keep another 300 and 150 decimal places respectively for finite indices.
    check(RATIO == Q(1, 10), "grid ratio")
    mass = [Q() for _ in range(301)]
    for (h, a), freq in Counter(pairs).items():
        d, b = abs(h-a), min(h, a)
        den = 10**450 * (11*10**d-9) * (11*10**b-1) * len(pairs)
        gap = [10**(300+d-abs(j-d)) + 10**(300-j) for j in range(301)]
        low = [10**(150+b-abs(k-b)) for k in range(150)]
        for t in range(1, 301):
            inner = sum(low[k]*gap[t-2*k] for k in range((t+1)//2))
            mass[t] += Q(81*freq*inner, den)
    margin, total = {}, {}
    below = sum(mass[:160])
    for t in range(160, 301):
        split = nba.Split(below, mass[t], 1-below-mass[t])
        if t in (160, 300):
            check(split == law.total(t), "total mismatch")
        check(min(split) >= 0, "negative total mass")
        total[f"{t}.0"] = list(map(float, split))
        below += mass[t]
        if t < 300:
            total[f"{t}.5"] = [float(below), 0.0, float(1-below)]
    for m in range(-30, 31):
        p = law.margin(m)
        margin[f"{m}.0"] = list(map(float, p))
        if m < 30:
            margin[f"{m+0.5:.1f}"] = [float(1-p.greater), 0.0, float(p.greater)]
    return margin, total


def run(outdir):
    """Write nba_summary.json and return its object. Never emit a partial card."""
    check(os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GITHUB_RUN_ID", "").isdigit(),
          "hosted Actions only")
    path = Path(outdir) / "nba_summary.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    check(not path.exists(), "existing result")
    receipts = {}
    report = dict(schema="nba.public.history.rerun.v1", slate=DAY.isoformat(), status="HOLD",
                  action_authority=False, market_input=False, research_only=True,
                  original_holds_unchanged=True, ratios=["1/10", "1/10"],
                  grid_order=["less", "equal", "greater"], margin="home minus away",
                  settlement="full game including overtime", receipts=receipts, rows=[])
    try:
        check(now().astimezone(nba.PT).date() == DAY, "outside target slate")
        board, receipts["board"] = fetch(None)
        games = fixtures(board)
        first = min(at for at, _, _ in games.values())
        check(now() < first, "slate started")
        histories, signed = {}, defaultdict(dict)
        teams = [str(n) for n in range(1, 31)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            for team, (data, rec) in zip(teams, pool.map(fetch, teams)):
                receipts[team] = rec
                histories[team] = previous(team, data, rec, games, signed)
        for proof in signed.values():
            ref, score = next(iter(proof.values()))
            check(set(proof) == set(ref[1:]) and all(v == (ref, score) for v in proof.values()),
                  "missing or inconsistent opponent final")
        check("401910115" in signed and set(signed["401910115"]) == {"5", "24"},
              "Pacific evening game missing")
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"opportunity16"))
        from nba_props import parse_box
        played={}
        for at,gid in sorted(histories['9'])[-15:]:
            game,rec=fetch(None,gid)
            c=game["header"]["competitions"][0]
            sides={str(x["id"]) for x in c["competitors"]}
            box=parse_box(game,gid,nba._instant(at),sides)
            observed=box["9"]
            check(sum(x[2] for x in observed.values())==histories['9'][at,gid][0],"team points")
            played[gid]="3975" in observed
            receipts["box"+gid]=dict(rec,positive_minutes=played[gid])
        cutoff = now()
        check(cutoff < first, "late acquisition")
        report["cutoff"] = cutoff.isoformat()
        rows = []
        for key, (tip, home, away) in sorted(games.items()):
            if key!="401910120": continue
            old, utc = support(home, away, histories, True)
            pairs, pt = support(home, away, histories, False)
            args = dict(home=home, away=away, slate=DAY.isoformat(), tip=tip.isoformat(),
                        cutoff=cutoff.isoformat())
            def bind(lineage):
                return tuple(nba.TeamHistory(t, receipts[t]["captured"], tuple(histories[t]), lineage[t])
                             for t in (home, away))
            changes = nba.history_changes(bind(utc), **args)
            expected = {"401910121": {"5": (5, 10, 15)}, "401910123": {"24": (5, 10, 15)}}
            check(changes == expected.get(key, {}), "unexpected calendar differences")
            check(away=="9","GS team")
            for state in (True,False):
                windows=[pairs[:30],pairs[30:60],pairs[60:90]]
                for width in (5,10,15):
                    selected=[histories[away][k][::-1] for k in pt[away][-width:] if played[k[1]]==state]
                    check(selected,"empty conditional window")
                    windows.append(selected)
                size=lcm(*map(len,windows))
                restricted=[p for w in windows for p in w*(size//len(w))]
                law=nba.candidate(restricted,bind(pt),**args,margin_ratio=RATIO,low_ratio=RATIO)
                margin,total=grid(law,restricted)
                rows.append(dict(id=key+("_in" if state else "_out"),event_id="NBA:"+key,
                    scenario="positive minutes" if state else "no recorded minutes",windows=list(map(len,windows)),
                    home_id=home,away_id=away,tip=tip.isoformat(),status="HOLD",pacific_lineage=pt,
                    support_sha256=support_hash(restricted),pairs=restricted,ph=float(law.home_win),
                    margin=float(law.mean_margin),total=float(law.mean_total),margin_grid=margin,total_grid=total))
        check(now() < first, "completion after start")
        report.update(rows=rows, computation="COMPLETE_RESEARCH_ONLY")
    except Exception as exc:
        report["computation"] = "BLOCKED"
        report["issue"] = str(exc) if type(exc) is ValueError else type(exc).__name__
    report["completed"] = now().isoformat()
    with path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, allow_nan=False, separators=(",", ":"))
    return report
