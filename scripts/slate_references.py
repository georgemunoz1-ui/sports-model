"""Offline, display-only references. Never inputs to a forecast, vote or price gate."""
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1] / "data" / "visual_references"
SCHEMA = "visual-references.v1"


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def _utc(s):
    _require(isinstance(s, str) and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)", s),
        "UTC timestamp required")
    value = datetime.fromisoformat(s.replace("Z", "+00:00"))
    _require(value.utcoffset() == timedelta(), "UTC required")
    return value


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _snapshot(s, game, start, cutoff):
    _require(type(s) is dict and set(s) == set(
        "kind source origin source_sha256 observed captured market period settlement sides".split()),
        "invalid snapshot fields")
    kind, source, market = s["kind"], s["source"], s["market"]
    _require(kind in ("model", "offer", "position") and market in ("ML", "ATS", "OU"),
             "unknown reference kind or market")
    _require(isinstance(source, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._+/-]{0,63}", source)
             and source == source.strip() and source.lower() not in ("unknown", "none", "n/a"),
             "invalid provider")
    _require(s["origin"] in ("provider_api", "provider_archive") and
             isinstance(s["source_sha256"], str) and re.fullmatch("[0-9a-f]{64}", s["source_sha256"]),
             "missing provider evidence")
    observed, captured = _utc(s["observed"]), _utc(s["captured"])
    _require(observed <= captured <= cutoff and captured < start, "outside pregame window")
    soccer = game["league"] == "MLS"
    three = soccer and market == "ML"
    _require(s["period"] == ("regulation_stoppage" if soccer else "full_including_ot")
             and s["settlement"] == ("three_way" if three else "two_way_push_refund"),
             "period or settlement mismatch")
    allowed = {"home", "away", "draw"} if three else (
        {"over", "under"} if market == "OU" else {"home", "away"})
    sides = s["sides"]
    _require(type(sides) is list and 1 <= len(sides) <= len(allowed), "invalid side count")
    seen, rows = set(), []
    for item in sides:
        _require(type(item) is dict and set(item) == {"side", "line", "value"}, "invalid side fields")
        side, line, val = item["side"], item["line"], item["value"]
        _require(side in allowed and side not in seen, "unknown or repeated side")
        seen.add(side)
        if market == "ML":
            _require(line is None, "winner requires null line")
        else:
            q = game.get("quote") or {}
            expected = q.get("home_line" if market == "ATS" else "total")
            _require(_number(expected) and _number(line) and line * 2 % 1 == 0
                     and line == (-expected if side == "away" else expected),
                     "missing or mismatched quoted line")
        _require(_number(val), "invalid number")
        if kind == "position":
            _require(val > 0 and val == round(val, 2), "invalid USD amount")
        elif kind == "offer":
            _require(0 < val < 1, "invalid offered probability")
        else:
            _require(0 <= val <= 1, "invalid model probability")
        rows.append(dict(kind=kind, source=source, observed=s["observed"], market=market,
                         side=side, line=line, value=val))
    if three and kind != "position":
        _require(seen == allowed, "incomplete three-way market")
    if kind == "model" and seen == allowed:
        _require(abs(sum(r["value"] for r in rows) - 1) < 1e-8, "probability mass mismatch")
    return rows


def references(game, day, cutoff):
    """Only matching snapshots are returned. A digest identifies bytes, not authority."""
    result = dict(rows=[], issues=[], sha256=None)
    unavailable = "External references unavailable"
    try:
        _require(date.fromisoformat(day).isoformat() == day, "invalid slate date")
        path = ROOT / (day + ".json")
        _require(not ROOT.is_symlink() and not path.is_symlink(), "linked archive")
        raw = path.read_bytes()
        result["sha256"] = hashlib.sha256(raw).hexdigest()
        archive = json.loads(raw, object_pairs_hook=_unique)
        _require(type(archive) is dict and set(archive) == {"schema", "day", "events"}
                 and archive["schema"] == SCHEMA and archive["day"] == day
                 and type(archive["events"]) is list, "invalid schema or date")
        start, at = _utc(game["start"]), _utc(cutoff)
        _require(start.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() == day,
                 "wrong Pacific slate day")
        events = [e for e in archive["events"] if isinstance(e, dict)
                  and (e.get("league"), e.get("id")) == (game["league"], game["id"])]
        _require(len(events) == 1, "missing or ambiguous event")
        e = events[0]
        _require(set(e) == {"league", "id", "start", "home", "away", "snapshots"}
                 and all(isinstance(e[k], str) and e[k] and e[k] == game[k]
                         for k in ("league", "id", "home", "away"))
                 and _utc(e["start"]) == start and e["home"] != e["away"]
                 and type(e["snapshots"]) is list and e["snapshots"], "invalid event binding")
        groups = {}
        for i, snapshot in enumerate(e["snapshots"]):
            try:
                complete = _snapshot(snapshot, game, start, at)
                key = (snapshot["kind"], snapshot["source"].casefold(), snapshot["market"])
                groups.setdefault(key, []).append(complete)
            except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
                result["issues"].append(f"{unavailable} for snapshot {i + 1} (binding failed)")
        for entries in groups.values():
            if len(entries) == 1:
                result["rows"].extend(entries[0])
            else:
                result["issues"].append(unavailable + " for duplicate provider market")
    except FileNotFoundError:
        result["issues"].append(unavailable + " (no archive)")
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        result["issues"].append(unavailable + " (archive or fixture binding failed)")
    return result
