"""Rebuild historical P0 NBA predictions from a pinned, price-blind archive."""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import gzip
import hashlib
import json
from pathlib import Path
import sys
from types import MappingProxyType

import numpy as np

FROZEN = "0429a29f8b4f274ef769968693aed929385247f1be7c0eb5f269cc07e4580476"
PARENTS = ("mean_variance", "combined")
EMBARGO = timedelta(hours=12)


def require(condition, why):
    if not condition:
        raise ValueError(why)


def digest(buf):
    return hashlib.sha256(buf).hexdigest()


def sha(path):
    return digest(Path(path).read_bytes())


def canonical(obj):
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), allow_nan=False,
        default=lambda x: x.isoformat(),
    ).encode()


def parent_code(root):
    """Check the parent manifest and every bound input before importing the fit."""
    root = Path(root).resolve()
    frozen = root / "output/frozen.json"
    require(sha(frozen) == FROZEN, "PARENT_PIN")
    for path in (frozen, root / "output/design.json"):
        for name, expected in json.loads(path.read_bytes())["files"].items():
            require(sha(root / name) == expected, "SOURCE_DRIFT " + name)
    before = sys.path[:]
    try:
        sys.path[:0] = [str(root / "patch"), str(root / "deps")]
        from research.council_lab import p0_matchup as fit, p0_walk as walk
    finally:
        sys.path[:] = before
    for obj in (fit, walk):
        require(Path(obj.__file__).resolve().is_relative_to(root / "patch"), "WRONG_IMPORT")
    return fit, walk


@dataclass(frozen=True)
class Record:
    league: str
    market: str
    parent: str
    event: str
    cutoff: datetime
    start: datetime
    training: tuple
    history_sha: str
    law_sha: str
    predicted: float
    observed: int


@dataclass(frozen=True, slots=True, init=False, eq=False)
class Archive:
    """Local replay only. Exposes neither a raw-array factory nor a live writer."""
    vetted: MappingProxyType
    laws: MappingProxyType

    def __init__(self, root):
        root = Path(root).resolve()
        model, walk = parent_code(root)
        rows = walk.load(root / "inputs/games.csv", root / "inputs/pace.csv")
        finals = {r.fixture.event: r for r in rows if r.fixture.league == "NBA"}
        expected = {
            f.event: (f, prior, cutoff, state)
            for f, prior, cutoff, state, ready in walk.blocks(rows)
            if ready and f.league == "NBA"
        }
        vetted, laws = {}, {}
        with gzip.open(root / "output/laws.jsonl.gz") as stream:
            for line in stream:
                law = json.loads(line)
                event = law["fixture"]["event"]
                if law["fixture"]["league"] != "NBA":
                    continue
                require(event in expected and event not in laws, "EVENT_SET")
                fixture, prior, cutoff, state = expected[event]
                require(state == law["train_sha256"] and
                        cutoff.isoformat() == law["cutoff"], "FIT_HISTORY")
                ids = tuple(r.fixture.event for r in prior)
                require(event not in ids and len(set(ids)) == len(ids), "IN_SAMPLE")
                require(cutoff < fixture.start and all(
                    r.fixture.start + EMBARGO < cutoff and r.fixture.league == "NBA"
                    for r in prior), "MISORDERED")
                rebuilt = dict(fixture=asdict(fixture), cutoff=cutoff, train_sha256=state,
                               **model.predict(fixture, prior, cutoff))
                require(walk.canonical(rebuilt) == line.strip(), "REPLAY_MISMATCH")
                laws[event] = line.strip()
                margin = np.subtract(law["home"], law["away"])
                final = finals[event]
                for parent in PARENTS:
                    predicted = float(np.asarray(law["weights"][parent]) @ margin)
                    vetted[parent, event] = Record(
                        "NBA", "margin", parent, event, cutoff, fixture.start, ids,
                        state, digest(line.strip()), predicted, final.x - final.y,
                    )
        require(len(expected) == 383 and set(expected) == set(laws), "COVERAGE")
        object.__setattr__(self, "vetted", MappingProxyType(vetted))
        object.__setattr__(self, "laws", MappingProxyType(laws))

    def history(self, parent, target):
        require(parent in PARENTS and (parent, target) in self.vetted, "BAD_TARGET")
        cutoff = self.vetted[parent, target].cutoff
        return tuple(r for (p, _), r in self.vetted.items()
                     if p == parent and r.start + EMBARGO < cutoff)
