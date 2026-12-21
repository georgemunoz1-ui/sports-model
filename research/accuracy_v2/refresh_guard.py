"""Read-only total refresh audit for ordered board.json files.

Run python -m research.accuracy_v2.refresh_guard first.json ... last.json
or pass the December 20 evidence ZIP as the sole argument. No final outcomes
or prices enter the keep decision. The CLI has no authenticated state adapter
and always retains the baseline on unexplained changes.
"""
import argparse
from datetime import datetime
import hashlib
import io
from fractions import Fraction
import json
import math
import re
import zipfile


def _time(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("missing UTC offset")
    return t


def _freeze(row):
    return _time(row["total_clock"] if "total_clock" in row else row["distribution_clock"])


def _digest(row):
    return hashlib.sha256(json.dumps(row, allow_nan=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _over(row, line, archive):
    """Conditional on a decision. Never compare probabilities at different lines."""
    if not _number(line):
        return None
    if _number(row.get("total_line")) and row["total_line"] == line:
        masses = [row.get("OU_" + k) for k in ("win", "loss", "push")]
        if (row.get("OU_side") in ("Over", "Under")
                and all(_number(p) and 0 <= p <= 1 for p in masses)
                and abs(sum(masses) - 1) < 1e-9):
            win, loss, _ = map(lambda p: Fraction(str(p)), masses)
            if win + loss:
                return (win if row["OU_side"] == "Over" else loss) / (win + loss)
    if archive is None:
        return None
    # Only these archived draws are available in the Dec 20 bundle.
    path = "refresh/late/evidence/draws/" + row["id"].replace(":", "-") + ".npz"
    if archive.namelist().count(path) != 1:
        return None
    raw = archive.read(path)
    if hashlib.sha256(raw).hexdigest() != row.get("sha256"):
        return None
    import numpy as np
    with np.load(io.BytesIO(raw), allow_pickle=False) as draws:
        if "total" in draws:
            total = draws["total"]
        else:
            home, away = draws["home"], draws["away"]
            if home.shape != away.shape:
                raise ValueError("unaligned score draws")
            total = home.astype(float) + away.astype(float)
        if (total.shape != (row["total_draws"],) or not np.isfinite(total).all()
                or any(k in draws for k in ("count", "counts", "multiplicity"))):
            raise ValueError("expected expanded total draws")
        decisions = int((total != line).sum())
        return Fraction(int((total > line).sum()), decisions) if decisions else None


def _valid_change(old, new, resolver):
    # Resolver is an independently trusted lookup, indexed by exact row hashes.
    # Never consume provenance claims embedded by the forecast producer.
    if resolver is None or _freeze(new) <= _freeze(old):
        return False
    a, b = _digest(old), _digest(new)
    state = resolver(old["id"], a, b)
    if not isinstance(state, dict):
        return False
    try:
        return (state["event_id"] == old["id"] and state["before"] == a
                and state["after"] == b and state["kind"] in ("personnel", "weather")
                and state["verified"] is True
                and all(re.fullmatch("[a-f0-9]{64}", state[k])
                        for k in ("old_state", "new_state", "receipt_sha256"))
                and state["old_state"] != state["new_state"]
                and (old["league"].upper() != "NFL" or (
                    state["kind"] == "personnel"
                    and old.get("nfl_personnel_sha256") == state["old_state"]
                    and new.get("nfl_personnel_sha256") == state["new_state"]))
                and _freeze(old) < _time(state["available_at"]) <= _freeze(new))
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def compare(prior, refresh, resolver=None, *, archive=None):
    """Return an audit record with a pointer to the retained projection only.

    A runner must keep the referenced forecast separately and reprice its draws
    at the desired line. Never transfer an old side or price to a new quote.
    """
    for row in (prior, refresh):
        if not all(isinstance(row[k], str) and row[k].strip()
                   for k in ("id", "league", "away", "home", "model")):
            raise ValueError("missing identity")
        if type(row["total"]) not in (float, int) or not math.isfinite(row["total"]):
            raise ValueError("invalid total")
    if any(prior[k] != refresh[k] for k in ("id", "league", "home", "away", "model")):
        raise ValueError("incompatible forecasts")
    start = _time(prior["start_PT"])
    if start != _time(refresh["start_PT"]) or not _time(prior["as_of"]) < _time(refresh["as_of"]):
        raise ValueError("incompatible clocks")
    changed = any(prior.get(k) != refresh.get(k) for k in ("total", "total10", "total90"))
    nfl = prior["league"].upper() == "NFL"
    delta = None
    if nfl:
        line = prior.get("total_line")
        before, after = (_over(r, line, archive) for r in (prior, refresh))
        if before is not None and after is not None:
            delta = (after - before) * 100
            changed = changed or delta != 0
    if any(not (_freeze(r) <= _time(r["as_of"]) < start) or r.get("started") is not False
           for r in (prior, refresh)):
        status = "OUTSIDE_PREGAME"
    elif _freeze(refresh) < _freeze(prior):
        status = "STALE_REFRESH"
    elif not changed:
        status = "UNCHANGED_SUMMARY"
    elif nfl and delta is None:
        status = "MISSING_FIXED_LINE_EVIDENCE"
    elif _valid_change(prior, refresh, resolver):
        status = "VERIFIED_STATE_CHANGE"
    else:
        status = "UNEXPLAINED_CHANGE"
    keep = refresh if status == "VERIFIED_STATE_CHANGE" else prior
    return dict(id=prior["id"], league=prior["league"], status=status,
                fixed_over_delta_pp=None if delta is None else float(delta),
                leverage_flag=None if delta is None else abs(delta) > 15,
                personnel_reconciled=(status == "VERIFIED_STATE_CHANGE") if nfl else None,
                prior_as_of=prior["as_of"], refresh_as_of=refresh["as_of"],
                prior_total=prior["total"], refresh_total=refresh["total"],
                delta=refresh["total"] - prior["total"],
                prior_hash=_digest(prior), refresh_hash=_digest(refresh),
                retained_hash=_digest(keep), retained_total=keep["total"],
                prior_line=prior.get("total_line"), refresh_line=refresh.get("total_line"),
                direction_flip=(bool(prior.get("OU_side")) and bool(refresh.get("OU_side"))
                                and prior["OU_side"] != refresh["OU_side"]),
                action_authority=False, official_units=0, selection="NO_PICK")


def _index(board):
    rows = {row["id"]: row for row in board}
    if not rows or len(rows) != len(board) or len({_time(x["as_of"]) for x in board}) != 1:
        raise ValueError("empty, duplicate or mixed snapshot")
    return rows


def audit(boards, resolver=None, *, archive=None):
    """Every new snapshot is checked against the last retained baseline."""
    if len(boards) < 2:
        raise ValueError("need two snapshots")
    retained = _index(boards[0])
    previous_time = _time(boards[0][0]["as_of"])
    report = []
    for board in boards[1:]:
        current = _index(board)
        now = _time(board[0]["as_of"])
        if current.keys() != retained.keys() or now <= previous_time:
            raise ValueError("slate mismatch or non-increasing snapshot")
        previous_time = now
        for key, row in current.items():
            record = compare(retained[key], row, resolver, archive=archive)
            report.append(record)
            if record["status"] == "VERIFIED_STATE_CHANGE":
                retained[key] = row
    return report


def aggregate_audit(paths):
    """Daily runner export adapter. Assembly is an upper bound, not a freeze receipt."""
    boards, sources, holds = [], [], []
    day = None
    for root in paths:
        receipt = json.loads((root/"display-verification.json").read_bytes())
        raw = (root/"board.json").read_bytes()
        meta = (root/"provenance.json").read_bytes()
        rows = json.loads(raw)
        if (receipt["schema"] != "sports.visible_card_verification.v1"
                or receipt["action_authority"] is not False or len(rows) != receipt["rows"]
                or receipt["files"]["board.json"] != hashlib.sha256(raw).hexdigest()
                or receipt["files"]["provenance.json"] != hashlib.sha256(meta).hexdigest()
                or day is not None and day != receipt["date"]):
            raise ValueError("UNBOUND_REFRESH_EXPORT")
        day = receipt["date"]
        at = json.loads(meta)["assembled_at_utc"]
        sources.append(dict(at=at, board=receipt["files"]["board.json"]))
        board = {}
        for r in rows:
            event = r["league"] + ":" + r["event_id"]
            if event in board:
                raise ValueError("REPEATED_EVENT")
            board[event] = None
            if (r["verified_pregame"] is not True or type(r["projected_total"]) not in (int,float)
                    or not r["model_id"] or _time(at) >= _time(r["start_utc"])):
                holds.append(dict(event=event, at=at, reason="NO_COMPARABLE_PREGAME_TOTAL"))
                continue
            board[event] = dict(id=event, league=r["league"], away=r["away"], home=r["home"],
                                model=r["model_id"], start_PT=r["start_utc"], started=False,
                                **{k: r[k] for k in ("OU_side", "OU_win", "OU_loss", "OU_push",
                                                     "total_line", "nfl_personnel_sha256") if k in r},
                                total=r["projected_total"], as_of=at, distribution_clock=at)
        boards.append(board)
    if len(boards)<2 or any(_time(a["at"]) >= _time(b["at"]) for a,b in zip(sources,sources[1:])):
        raise ValueError("NEED_ORDERED_EXPORTS")
    events = set.union(*(set(b) for b in boards))
    common = sorted(k for k in events if all(b.get(k) for b in boards))
    for k in sorted(events-set(common)):
        for b,src in zip(boards,sources):
            if k not in b:
                holds.append(dict(event=k, at=src["at"], reason="MISSING_EVENT"))
    reports = audit([[b[k] for k in common] for b in boards]) if common else []
    return dict(date=day, sources=sources, comparisons=reports, holds=holds, action_authority=False,
                official_units=0, selection="NO_PICK", status="REVIEW" if holds or any(
                    r["status"]!="UNCHANGED_SUMMARY" for r in reports) else "UNCHANGED")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+")
    paths = parser.parse_args().paths
    if len(paths) == 1 and zipfile.is_zipfile(paths[0]):
        with zipfile.ZipFile(paths[0]) as archive:
            names = ("live20/board.json", "refresh/board.json",
                     "refresh/update/board.json", "refresh/late/board.json")
            if any(archive.namelist().count(name) != 1 for name in names):
                parser.error("missing or duplicate snapshot")
            boards = [json.loads(archive.read(name)) for name in names]
            report = audit(boards, archive=archive)
    else:
        boards = []
        for path in paths:
            with open(path, encoding="utf-8") as src:
                boards.append(json.load(src))
        report = audit(boards)
    print(json.dumps(report, indent=2, allow_nan=False))
