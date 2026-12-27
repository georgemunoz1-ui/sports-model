"""Expanding, embargoed P0 blocks. This phase never opens the quote archive."""
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from research.council_lab.p0_matchup import CUP, Final, Fixture, predict, require

PACIFIC = ZoneInfo("America/Los_Angeles")
GAMES = "league id home away home_score away_score neutral start day week".split()
PACE = "league id home away home_count away_count kind source".split()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=lambda t: t.isoformat()).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def keyed(path, schema=None):
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        require(schema is None or reader.fieldnames == schema, "unexpected fields")
        out = {}
        for row in reader:
            require(None not in row and row["id"] not in out, "duplicate or extra field")
            out[row["id"]] = row
        return out


def day(f):
    return f.start.astimezone(PACIFIC).date()


def load(games, activity):
    raw = keyed(games, GAMES)
    counts = keyed(activity, PACE)
    require(set(raw) - {CUP} == set(counts), "activity coverage")
    result = []
    for eid, r in raw.items():
        if eid == CUP:
            require(r["league"] == "NBA", "cup")
            continue
        a = counts[eid]
        require(all(r[k] == a[k] for k in ("league", "home", "away")),
                "activity identity")
        require(r["neutral"] in ("0", "1"), "neutral")
        f = Fixture(r["league"], eid, r["home"], r["away"], r["neutral"] == "1",
                    datetime.fromisoformat(r["start"]), int(r["week"] or 0))
        require(day(f).isoformat() == r["day"], "day")
        result.append(Final(f, int(r["home_score"]), int(r["away_score"]),
                            int(a["home_count"]), int(a["away_count"]),
                            a["kind"], a["source"]))
    return sorted(result, key=lambda r: (r.fixture.start, r.fixture.event))


def blocks(rows, last="2026-12-21"):
    by_league = defaultdict(list)
    fixtures = defaultdict(list)
    for r in rows:
        f = r.fixture
        if day(f).isoformat() <= last:
            by_league[f.league].append(r)
            fixtures[f.league, f.week or day(f)].append(f)
    for (league, block), targets in sorted(fixtures.items()):
        cutoff = datetime.combine(min(map(day, targets)), time.min, tzinfo=PACIFIC)
        prior = [r for r in by_league[league]
                 if r.fixture.start + timedelta(hours=12) < cutoff and
                 (not r.fixture.week or r.fixture.week < block)]
        counts = Counter(t for r in prior for t in (r.fixture.home, r.fixture.away))
        state = digest(canonical([asdict(r) for r in prior]))
        for f in targets:
            ready = len(prior) >= 24 and min(counts[f.home], counts[f.away]) >= 3
            yield f, prior, cutoff, state, ready


def freeze(rows, out):
    out.mkdir(exist_ok=True, parents=True)
    n = Counter()
    with (out / "folds.csv").open("w", newline="") as stream:
        w = csv.writer(stream)
        w.writerow("league id day cutoff training_count last_start train_sha256 status".split())
        with (out / "laws.jsonl.gz").open("wb") as binary, gzip.GzipFile(
                filename="", fileobj=binary, mode="wb", compresslevel=4, mtime=0) as gz:
            for f, prior, cutoff, state, ready in blocks(rows):
                status = "forecast" if ready else "warmup"
                n[f.league, status] += 1
                w.writerow([f.league, f.event, day(f), cutoff.isoformat(), len(prior),
                            prior[-1].fixture.start.isoformat() if prior else "", state, status])
                if ready:
                    dist = predict(f, prior, cutoff)
                    gz.write(canonical(dict(fixture=asdict(f), cutoff=cutoff,
                                            train_sha256=state, **dist)) + b"\n")
    print(sorted(n.items()), flush=True)
