"""Hosted-only retrospective matchup reference for the December 13 research review."""
import csv
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import random
import time
import urllib.request
from zipfile import ZipFile

assert os.environ["GITHUB_ACTIONS"] == "true"
now = lambda: dt.datetime.now(dt.timezone.utc)
kickoff = dt.datetime.fromisoformat("2026-12-14T01:20:00+00:00")
assert now() < kickoff
out = Path("buf-gb-output")
out.mkdir()
source = Path("nfl.zip")
assert hashlib.sha256(source.read_bytes()).hexdigest() == "a5695d5394620d44ca3128dd41427c4f45a6da4fcefcacb8c1b02193aa0b31a5"
with ZipFile(source) as z:
    raw = z.read("state_source/nfl/games.csv")
assert hashlib.sha256(raw).hexdigest() == "c31c71da8ba488d636a1e2eb8f699f85fafdaf7816673d0f9700a1dd9f74e74a"
games = list(csv.DictReader(raw.decode().splitlines()))
teams = ("BUF", "GB")
prior = {}
for team in teams:
    prior[team] = sorted([g for g in games if g["game_type"] == "REG" and g["gameday"] < "2026-12-13"
                          and team in (g["away_team"], g["home_team"]) and g["away_score"] and g["home_score"]],
                         key=lambda g: g["gameday"])[-15:]
    assert len(prior[team]) == 15 and len({g["game_id"] for g in prior[team]}) == 15

def oriented(g, team, scores):
    return scores if g["away_team"] == team else scores[::-1]

def reference(pool, name, seed):
    # Resample intact paired scores. Half the draws use each team's perspective.
    rng = random.Random(seed)
    pairs = [rng.choice(pool[i % 2]) for i in range(100000)]
    path = out / (name + ".csv")
    with path.open("w") as fp:
        writer = csv.writer(fp)
        writer.writerow(teams)
        writer.writerows(pairs)
    return {"seed": seed, "count": len(pairs), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "source_pairs": pool}

report = {"event": "2026_14_BUF_GB", "start": kickoff.isoformat(), "source": 16667735354,
          "model": "empirical_paired_score_reference.v1", "market_input": False,
          "action_authority": False, "official_release_eligible": False,
          "prior": {t:[g["game_id"] for g in prior[t]] for t in teams},
          "samples": {}, "stats": {}, "errors": {}, "captures": {}}
for window in (5, 10, 12, 15):
    pool = [[oriented(g, team, [int(g["away_score"]), int(g["home_score"])])[::direction]
             for g in prior[team][-window:]] for team, direction in zip(teams, (1, -1))]
    key = "games" + str(window)
    report["samples"][key] = reference(pool, key, 12132026 + window)

halves = [[], []]
players = {"BUF": {"Josh Allen": "passing", "James Cook III": "rushing"},
           "GB": {"Jordan Love": "passing", "Josh Jacobs": "rushing", "Christian Watson": "receiving",
                  "Matthew Golden": "receiving"}}
for side, team in enumerate(teams):
    for g in prior[team][-12:]:
        try:
            assert g["season"] == "2026"
            ident = g["espn"]
            url = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary?event=" + ident
            with urllib.request.urlopen(url, timeout=6) as response:
                body = response.read()
            data = json.loads(body)
            comp = data["header"]["competitions"][0]
            assert str(comp["id"]) == ident and comp["status"]["type"]["completed"]
            sides = {c["homeAway"]: c for c in comp["competitors"]}
            for label, c in sides.items():
                assert int(c["score"]) == int(g[label + "_score"])
            assert sides["away" if team == g["away_team"] else "home"]["team"]["abbreviation"] == team
            (out / (ident + ".json")).write_bytes(body)
            report["captures"][ident] = [url, now().isoformat(), hashlib.sha256(body).hexdigest()]
            q = [sum(int(float(v["displayValue"])) for v in sides[k]["linescores"][:2]) for k in ("away","home")]
            assert all(len(s["linescores"]) >= 4 for s in sides.values())
            halves[side].append(oriented(g, team, q)[::1 if side == 0 else -1])
            box = next(p for p in data["boxscore"]["players"] if p["team"]["abbreviation"] == team)
            for stat in box["statistics"]:
                for p in stat["athletes"]:
                    name = p["athlete"]["displayName"]
                    if name == "James Cook":
                        name = "James Cook III"
                    if players[team].get(name) == stat["name"]:
                        line = dict(zip(stat["labels"],p["stats"]))
                        report["stats"].setdefault(name, []).append([ident, line])
        except Exception as exc:
            report["errors"][g["game_id"]] = str(exc)[:140]
        time.sleep(0.2)
if all(len(h) == 12 for h in halves):
    report["samples"]["first_half"] = reference(halves, "first_half", 12132100)
assert not report["errors"] and len(report["stats"]) == 6 and "first_half" in report["samples"]
report["finished"] = now().isoformat()
assert now() < kickoff
(out / "report.json").write_text(json.dumps(report, indent=2))
print(report["finished"], report["errors"], list(report["samples"]))
