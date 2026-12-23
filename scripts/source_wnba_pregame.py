"""Capture and replay league bulletin sections bound to real WNBA fixtures.

The registry's six historical slots have no authoritative event mapping.
This producer creates separate, prospective event IDs and cannot assign slots.
"""
from __future__ import annotations

from collections import Counter
import datetime as dt
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from scripts import source_wnba_recovery as w

ERRORS = (AttributeError, ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError)
FORMAT = "Injury-Report_%Y-%m-%d_%I_%M%p.pdf"


def editions(at):
    """Only already elapsed publication slots. Early morning probes use the preceding evening."""
    if at.utcoffset() != dt.timedelta(0):
        raise ValueError("WNBA_CAPTURE_UTC_REQUIRED")
    p = (at - dt.timedelta(minutes=2)).astimezone(w.ET)
    if p.hour < 8:
        p = (p-dt.timedelta(days=1)).replace(hour=21, minute=45)
    latest = p.replace(minute=(p.minute//15)*15, second=0, microsecond=0)
    previous = latest - dt.timedelta(minutes=(latest.minute+15) % 60 or 60)
    return (latest, previous)


def sections(raw, slot, seen, game):
    """Validate PDF header, creation time, exact matchup and printed tip, then bind each side."""
    text, created = w._pdf_text(raw, slot)
    issued = dt.datetime.fromisoformat(created)
    tip = w._start(game)
    if (seen.utcoffset() != dt.timedelta(0) or not issued <= seen < tip or
            not dt.timedelta(0) < tip-issued <= dt.timedelta(hours=24)):
        raise ValueError("WNBA_BULLETIN_OUTSIDE_WINDOW")
    evidence = list(w._sections(text, game))
    if (len(evidence) != 2 or len({x["team_id"] for x in evidence}) != 2 or
            len({x["team"] for x in evidence}) != 2):
        raise ValueError("WNBA_SECTION_IDENTITIES")
    for row in evidence:
        row["section_status"] = ("NAMED_SECTION_REVIEW_REQUIRED" if row["status"]=="ARCHIVE_SECTION_ONLY"
                                 else row["status"])
        del row["status"]
        row["created_utc"] = created
        row["report_sha256"] = sha256(raw).hexdigest()
        row["retrieved_utc"] = seen.isoformat()
    return evidence


def collect(folder, games, at, binding, *, saved=None):
    """Use the latest available report as a whole. Never union players across editions."""
    folder = Path(folder)
    if saved is None:
        folder.mkdir(parents=True, exist_ok=False)
    if len({g["gameId"] for g in games}) != len(games):
        raise ValueError("WNBA_DUPLICATE_EVENT")
    active = [g for g in games if w._start(g)>at]
    docs, results = [], {}
    if active:
        for slot in editions(at):
            name = slot.strftime(FORMAT)
            path = folder / name
            url = w._ARCHIVE + name
            if saved is None:
                try:
                    raw = w._download(url)
                except OSError as exc:
                    status = getattr(exc,"code",None)
                    docs.append(dict(name=name, url=url, failure=type(exc).__name__, http=status))
                    if status==404:
                        continue
                    break
                seen = dt.datetime.now(w.UTC)
                with path.open("xb") as f:
                    f.write(raw)
            else:
                record = saved["documents"][len(docs)]
                if record.get("failure"):
                    if record["name"]!=name or record["url"]!=url or path.exists():
                        raise ValueError("WNBA_FAILED_RECEIPT")
                    docs.append(record)
                    if record.get("http")==404:
                        continue
                    break
                if path.is_symlink() or not 0 < path.stat().st_size <= w._MAX:
                    raise ValueError("WNBA_RECEIPT_FILE")
                raw = path.read_bytes()
                seen = dt.datetime.fromisoformat(record["retrieved_utc"])
            if not at <= seen <= dt.datetime.now(w.UTC):
                raise ValueError("WNBA_RECEIPT_CLOCK")
            docs.append(dict(name=name,url=url,sha256=sha256(raw).hexdigest(),retrieved_utc=seen.isoformat()))
            for game in active:
                try:
                    results[game["gameId"]] = sections(raw,slot,seen,game)
                except ERRORS as exc:
                    results[game["gameId"]] = dict(hold=str(exc)[:100])
            break
    for game in games:
        results.setdefault(game["gameId"], dict(hold="NO_REPORT" if w._start(game)>at else "START_PASSED"))
    status = Counter(s["section_status"] for rows in results.values() if isinstance(rows,list) for s in rows)
    result = dict(schema="research.wnba_prospective_reports.v1", at_utc=at.isoformat(), binding=binding,
                  events=results, documents=docs, team_sections=dict(status),
                  historical_slots=[], credited_units=0, numerical_model_use=False, action_authority=False)
    if saved is not None and result != saved:
        raise ValueError("WNBA_REPORT_REPLAY")
    if saved is None:
        with (folder/"report.json").open("x") as file:
            json.dump(result,file,sort_keys=True,allow_nan=False)
    return result
