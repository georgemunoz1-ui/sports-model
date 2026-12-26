"""Local NBA regular-season training capture. Run as python -m scripts.capture_nba_training.

Use NBA identifiers and a known scheduled UTC tip. No ESPN ID substitution.
Possessions are the two full-game team counts reported by BoxScoreAdvancedV3.
An action's possession field is a team identifier, never a possession counter.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("BoxScore", "BoxScoreAdvancedV3", "PlayByPlay")
MAX_SIZE = 16_000_000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def utc():
    return datetime.now(timezone.utc)


def instant(value):
    require(isinstance(value, str) and "T" in value, "explicit game UTC required")
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(d.utcoffset() is not None, "missing UTC offset")
    return d.astimezone(timezone.utc)


def encoded(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def fixture(game_id, home, away, start):
    require(isinstance(game_id, str) and re.fullmatch(r"002[0-9]{7}", game_id),
            "NBA regular-season game ID required")
    require(all(type(i) is int and 1610612737 <= i <= 1610612766 for i in (home, away))
            and home != away, "distinct NBA team IDs required")
    tip = instant(start)
    require(tip < utc() and (tip.year - (tip.month < 8)) % 100 == int(game_id[3:5]),
            "future start or mismatched season")
    return dict(game_id=game_id, home_id=home, away_id=away, game_utc=tip.isoformat())


def _provider(kind, gid, seconds):
    # Import only in the time-bounded local process. A missing dependency fails closed.
    if kind == "BoxScore":
        from nba_api.live.nba.endpoints.boxscore import BoxScore
        return BoxScore(game_id=gid, timeout=seconds)
    if kind == "PlayByPlay":
        from nba_api.live.nba.endpoints.playbyplay import PlayByPlay
        return PlayByPlay(game_id=gid, timeout=seconds)
    if kind == "BoxScoreAdvancedV3":
        from nba_api.stats.endpoints.boxscoreadvancedv3 import BoxScoreAdvancedV3
        return BoxScoreAdvancedV3(game_id=gid, start_period=0, end_period=0,
                                  start_range=0, end_range=0, range_type=0, timeout=seconds)
    raise ValueError("unexpected NBA source")


def _worker():
    try:
        provider = _provider(sys.argv[1], sys.argv[2], float(sys.argv[3]))
        raw = encoded(provider.get_dict())
        require(len(raw) <= MAX_SIZE, "response too large")
        sys.stdout.buffer.write(raw)
    except Exception as error:
        # Do not echo upstream error text, credentials or payloads to logs.
        print(type(error).__name__, file=sys.stderr)
        raise SystemExit(2)


def bounded(argv, seconds):
    require(math.isfinite(seconds) and 0 < seconds <= 120, "invalid wall timeout")
    deadline = time.monotonic() + seconds
    # A socket idle timeout alone would permit an indefinitely trickling stream.
    with subprocess.Popen(argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            out, err = child.communicate(timeout=max(0., deadline - time.monotonic()))
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(argv, seconds)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise TimeoutError("NBA request wall-clock timeout") from None
        if child.returncode:
            if b"ModuleNotFoundError" in err:
                raise RuntimeError("nba_api or a dependency unavailable on this machine")
            raise RuntimeError("NBA endpoint failed")
    require(0 < len(out) <= MAX_SIZE, "empty or oversized response")
    return json.loads(out)


def request(kind, gid, timeout):
    require(kind in SOURCES, "unknown source")
    code = "from scripts.capture_nba_training import _worker; _worker()"
    return bounded([sys.executable, "-B", "-c", code, kind, gid, str(timeout)], timeout)


def count(value):
    if isinstance(value, str) and re.fullmatch("[0-9]+", value):
        value = int(value)
    require(type(value) is int and 0 <= value < 1000, "invalid score")
    return value


def normalize(expected, docs):
    expected = fixture(expected["game_id"], expected["home_id"], expected["away_id"], expected["game_utc"])
    require(set(docs) == set(SOURCES), "incomplete sources")
    require(all(d["meta"]["code"] == 200 for d in docs.values()), "NBA response status")
    box = docs["BoxScore"]["game"]
    advanced = docs["BoxScoreAdvancedV3"]["boxScoreAdvanced"]
    pbp = docs["PlayByPlay"]["game"]
    gid = expected["game_id"]
    require(all(d["gameId"] == gid for d in (box, advanced, pbp)), "wrong NBA fixture")
    require(instant(box["gameTimeUTC"]) == instant(expected["game_utc"]), "wrong scheduled tip")
    end = box["period"]
    require(box["gameStatus"] == 3 and box["regulationPeriods"] == 4 and
            type(end) is int and 4 <= end <= 50, "unconfirmed final")
    scores, possessions = [], []
    teams = {expected["home_id"], expected["away_id"]}
    for side in ("home", "away"):
        k = side + "Team"
        tid = expected[side + "_id"]
        require(box[k]["teamId"] == advanced[k]["teamId"] == advanced[k + "Id"] == tid,
                "NBA side mismatch")
        scores.append(count(box[k]["score"]))
        p = advanced[k]["statistics"]["possessions"]
        require(type(p) in (float, int) and math.isfinite(p) and p > 0, "invalid possessions")
        possessions.append(p)
    require(scores[0] != scores[1], "tied NBA final")
    actions = pbp["actions"]
    require(isinstance(actions, list) and actions, "missing play-by-play")
    seen, owners, closed = set(), set(), set()
    previous = 1
    for a in actions:
        key, period = a["actionNumber"], a["period"]
        require(type(key) is int and key > 0 and key not in seen, "duplicate or invalid action")
        require(type(period) is int and previous <= period <= end and
                isinstance(a["actionType"], str) and a["actionType"].strip(), "period or action")
        game_end = a["actionType"] == "game" and a.get("subType") == "end"
        if game_end:
            require(a is actions[-1] and period == end and period in closed, "early game end")
        else:
            require(period not in closed, "play after period end")
        previous = period
        seen.add(key)
        for field in ("teamId", "possession"):
            value = a.get(field)
            if value is None or (type(value) is int and value == 0):
                continue
            require(type(value) is int and value in teams, "foreign team in play-by-play")
            if field == "possession":
                owners.add(value)
        if a["actionType"] == "period" and a.get("subType") == "end":
            require(period not in closed, "duplicate period end")
            if period == end:
                require([count(a["scoreHome"]), count(a["scoreAway"])] == scores,
                        "last period score mismatch")
            closed.add(period)
    last = actions[-1]
    require(owners == teams and closed == set(range(1, end + 1)) and
            last["actionType"] in ("period", "game") and last["subType"] == "end" and
            [count(last["scoreHome"]), count(last["scoreAway"])] == scores,
            "incomplete play-by-play or mismatched score")
    mean_possessions = possessions[0] / 2 + possessions[1] / 2
    require(math.isfinite(mean_possessions) and mean_possessions > 0, "invalid mean possessions")
    row = dict(event_id="NBA:" + gid, game_utc=expected["game_utc"],
               home_team=str(expected["home_id"]), away_team=str(expected["away_id"]),
               home_pts=scores[0], away_pts=scores[1], possessions=mean_possessions)
    return dict(fitter_row=row, home_possessions=possessions[0], away_possessions=possessions[1],
                possession_method="MEAN_OF_NBA_ADVANCED_TEAM_POSSESSIONS", periods=end,
                action_count=len(seen))


def capture(expected, timeout=25):
    from scripts.training_boundary import make_training_receipt, verify_training_receipt

    expected = fixture(expected["game_id"], expected["home_id"], expected["away_id"], expected["game_utc"])
    folder = ROOT
    for segment in ("data", "training", "nba"):
        folder = folder / segment
        require(not folder.is_symlink(), "redirected training directory")
    gid = expected["game_id"]
    target = folder / (gid + ".json")
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    docs, receipts = {}, {}
    for kind in SOURCES:
        started = utc()
        doc = request(kind, gid, timeout)
        finished = utc()
        require(instant(expected["game_utc"]) < started <= finished, "capture chronology")
        docs[kind] = doc
        receipts[kind] = dict(requested_at_utc=started.isoformat(), retrieved_at_utc=finished.isoformat(),
                              canonical_sha256=hashlib.sha256(encoded(doc)).hexdigest(), response=doc)
    result = normalize(expected, docs)
    payload = dict(schema="nba-training-v1", league="NBA", fixture=expected, **result,
                   result_available_at_utc=finished.isoformat(), sources=receipts,
                   historical_availability_proven=False, market_features_used=False,
                   forward_eligible=False, action_authority=False)
    receipt = make_training_receipt(payload)
    data = encoded(receipt)
    require(verify_training_receipt(json.loads(data)) == payload, "invalid training envelope")
    folder.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as f:
        f.write(data)
    return target


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--game-id", required=True)
    p.add_argument("--home-team-id", required=True, type=int)
    p.add_argument("--away-team-id", required=True, type=int)
    p.add_argument("--game-utc", required=True)
    p.add_argument("--timeout", type=float, default=25, help="wall seconds per request, max 120")
    a = p.parse_args(argv)
    if os.getenv("GITHUB_ACTIONS") == "true":
        p.exit(2, "MODEL_NOT_APPROVED LOCAL_NBA_TRAINING_ONLY\n")
    try:
        expected = fixture(a.game_id, a.home_team_id, a.away_team_id, a.game_utc)
        print(capture(expected, a.timeout))
    except TimeoutError:
        p.exit(2, "PIPELINE_FAILURE REQUEST_TIMEOUT\n")
    except (OSError, RuntimeError, KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        p.exit(2, f"PIPELINE_FAILURE NBA_INPUT_OR_PROVIDER_{type(exc).__name__}\n")


if __name__ == "__main__":
    main()
