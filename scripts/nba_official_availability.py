"""Independent NBA bulletin and native player-clock audit. No model or gate inputs.

Replay with python -m scripts.nba_official_availability PATH_TO_AVAILABILITY.
The PDF is a team-level source with a document clock. It cannot re-date an
ESPN player designation or establish when that designation first appeared.
"""
from __future__ import annotations

import argparse
from collections import Counter
import datetime as dt
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from models.common.discrete_research import stamp, writer_clock
from models.current import availability as native
from scripts.prepare_rosters import write_once
from scripts.source_model_enrichment import NBA

ET = ZoneInfo("America/New_York")
INDEX = "https://www.nba.com/players/injury-report"
BASE = "https://ak-static.cms.nba.com/referee/injury/"
NAME = "Injury-Report_%Y-%m-%d_%I_%M%p.pdf"
MAX_BYTES = 4_000_000
SIDES = ("away", "home")


def require(ok, error):
    if not ok:
        raise ValueError(error)


def latest(raw, at):
    """Only follow an exact official link present at index retrieval."""
    pattern = r'''<a\b[^>]*?\shref=["']''' + re.escape(BASE) + r'''(Injury-Report_\d{4}-\d\d-\d\d_\d\d_\d\d[AP]M\.pdf)["']'''
    links = set()
    for name in re.findall(pattern, raw.decode()):
        local = dt.datetime.strptime(name, NAME).replace(tzinfo=ET)
        require(local.replace(fold=1).utcoffset() == local.utcoffset(), "AMBIGUOUS_REPORT_CLOCK")
        if local <= at:
            links.add((local, BASE + name))
    require(links, "NO_PUBLISHED_LINK")
    return max(links)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(root, url):
    req = Request(url, headers={"User-Agent": "sports-model-research/1"})
    with build_opener(NoRedirect()).open(req, timeout=12) as response:
        require(response.status == 200 and response.url == url, "NBA_ROUTE")
        raw = response.read(MAX_BYTES + 1)
    retrieved = writer_clock()
    require(0 < len(raw) <= MAX_BYTES, "NBA_SIZE")
    return dict(url=url, status=200, retrieved_utc=retrieved, response=native.put(root, raw))


def acquire(root):
    """Never use a prior PDF to mask a missing or inaccessible latest report."""
    sources = {}
    try:
        sources["index"] = idx = fetch(root, INDEX)
        _, url = latest(native.raw(root, idx["response"]), stamp(idx["retrieved_utc"]))
        sources["report"] = fetch(root, url)
    except (OSError, ValueError) as exc:
        sources["failure"] = f"{type(exc).__name__}:{exc}"
    if "report" in sources:
        from scripts.nba_availability_readiness import PLAYERS, producer
        try:
            sources["roster"] = dict(fetch(root, PLAYERS), producer=producer())
        except (ValueError, OSError) as exc:
            sources["roster_failure"] = f"{type(exc).__name__}:{exc}"
    return sources


def read_pdf(raw, expected):
    require(raw.startswith(b"%PDF-"), "NOT_PDF")
    info = subprocess.check_output(["pdfinfo", "-isodates", "-"], input=raw, timeout=10).decode()
    match = re.search(r"^CreationDate:\s+(\S+)", info, re.M)
    require(match, "MISSING_DOCUMENT_CLOCK")
    created = stamp(match[1])
    require(expected <= created < expected + dt.timedelta(minutes=1), "DOCUMENT_CLOCK_MISMATCH")
    text = subprocess.check_output(["pdftotext", "-layout", "-", "-"], input=raw, timeout=10).decode()
    labels = re.findall(r"Injury Report:\s*([^\n]+)", text)
    require(set(labels) == {expected.strftime("%m/%d/%y %I:%M %p")}, "REPORT_HEADER_MISMATCH")
    pages = re.findall(r"Page (\d+) of (\d+)", text)
    require(pages == [(str(i + 1), str(len(labels))) for i in range(len(labels))], "INCOMPLETE_PDF")
    return text, created


def sections(text):
    """Carry date/time across printed pages but never into a new game block."""
    date = time = active = None
    games = {}
    for line in text.splitlines():
        if m := re.match(r"^\s*(\d\d/\d\d/\d{4})\s", line):
            date, time, active = m[1], None, None
        if m := re.search(r"(\d\d:\d\d) \(ET\)", line):
            time, active = m[1], None
        if m := re.search(r"\b([A-Z]{3})@([A-Z]{3})\b", line):
            key = (date, time, NBA.get(m[1]), NBA.get(m[2]))
            require(date and time and all(key) and key not in games, "INVALID_GAME_SECTION")
            games[key] = active = []
        if active is not None:
            active.append(line)
    return games


def team_section(text, labels=None):
    if text is None:
        return {"status": "TEAM_OMITTED"}
    # Require affirmative language. Empty, omitted and unsubmitted are distinct.
    head = text.splitlines()[0].strip() if text else ""
    # Only the player and designation columns count. Treat an unknown or
    # wrapped designation as unresolved rather than crediting a partial list.
    statuses, names = [], []
    for line in text.splitlines():
        if ", " not in line:
            if labels is not None and re.search(r"\s{2,}(Out|Doubtful|Questionable|Probable|Available)\b", line):
                return {"status": "UNRESOLVED_SECTION"}
            continue
        columns = re.split(r"\s{2,}", line.strip())
        if ", " not in columns[0]:
            continue
        if len(columns) < 2 or columns[1] not in {"Out", "Doubtful", "Questionable", "Probable", "Available"}:
            return {"status": "UNRESOLVED_SECTION"}
        statuses.append(columns[1])
        names.append((columns[0], columns[1]))
    if head == "NOT YET SUBMITTED" and not statuses:
        return {"status": "NOT_SUBMITTED"}
    if head in {"NO INJURIES TO REPORT", "NO INJURIES REPORTED"} and not statuses:
        return {"status": "EXPLICIT_NO_INJURIES"}
    if not statuses or "NOT YET SUBMITTED" in text or "NO INJURIES" in text:
        return {"status": "UNRESOLVED_SECTION"}
    if labels is not None:
        labels.extend(names)
    return {"status": "LISTED", "observed_designations": dict(Counter(statuses))}


def match(event, games, issued, cutoff, labels=None):
    tip = stamp(event["start_time_utc"])
    if cutoff >= tip:
        return {"status": "POST_START"}
    if tip - issued > native.REPORT_TTL:
        return {"status": "REPORT_EXPIRES_BEFORE_TIP"}
    local = tip.astimezone(ET)
    away, home = (event[s + "_team"] for s in SIDES)
    key = (local.strftime("%m/%d/%Y"), local.strftime("%I:%M"), away, home)
    # NBA prints no meridiem in game rows. Do not guess for morning games.
    if key not in games or local.hour < 12 or local.second or local.microsecond:
        return {"status": "UNMATCHED_GAME"}
    text = "\n".join(games[key])
    if text.count(away) > 1 or text.count(home) > 1 or (away in text and home in text and text.index(away) >= text.index(home)):
        return {"status": "AMBIGUOUS_TEAM_SECTION"}
    teams = {}
    for side, label in zip(SIDES, (away, home)):
        section = text.partition(label)[2] if label in text else None
        if side == "away" and section is not None:
            section = section.partition(home)[0]
        teams[side] = team_section(section, labels[side] if labels is not None else None)
    both = all(x["status"] in {"LISTED", "EXPLICIT_NO_INJURIES"} for x in teams.values())
    return {"status": "BOTH_TEAM_SECTIONS" if both else "INCOMPLETE_TEAM_SECTIONS", **teams}


def official(root, sources, cutoff, items):
    if sources.get("failure"):
        return {"status": "ACQUISITION_FAILED"}
    idx, pdf = sources["index"], sources["report"]
    index_time, received = stamp(idx["retrieved_utc"]), stamp(pdf["retrieved_utc"])
    require(idx["url"] == INDEX and idx["status"] == pdf["status"] == 200, "NBA_ROUTE")
    require(index_time <= received <= cutoff and cutoff - index_time <= native.CAPTURE_TTL, "NBA_CAPTURE_CLOCK")
    expected, url = latest(native.raw(root, idx["response"]), index_time)
    require(pdf["url"] == url, "NBA_LINK_MISMATCH")
    text, created = read_pdf(native.raw(root, pdf["response"]), expected)
    require(created <= index_time, "NBA_DOCUMENT_FROM_FUTURE")
    games = sections(text)
    labels = {eid: {s: [] for s in SIDES} for eid in items}
    rows = {eid: match(item["event"], games, expected.astimezone(dt.timezone.utc), cutoff,
                       labels[eid] if "roster" in sources else None)
            for eid, item in items.items()}
    result = {"status": "PARSED" if games else "NO_GAME_SECTIONS", "events": rows,
            "document_created_utc": created.isoformat(), "report_label_et": expected.isoformat(),
            "publication_time_verified": False, "coverage": dict(Counter(r["status"] for r in rows.values()))}
    if "roster" in sources:
        from scripts.nba_availability_readiness import readiness
        try:
            result["identity"] = readiness(root, sources, items, cutoff, rows, labels)
        except (KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
            result["identity"] = dict(status="ROSTER_HOLD", reason=str(exc), numerical_use=False)
    elif "roster_failure" in sources:
        result["identity"] = dict(status="ROSTER_UNAVAILABLE", numerical_use=False)
    return result


def native_clocks(root, item, cutoff):
    """Census all teams, even when report_features already failed on its first stale row."""
    event = item["event"]
    tip = stamp(event["start_time_utc"])
    result = {"event": event, "source_hold": item.get("hold"), "team_report": item.get("team_report")}
    if not item.get("team_report"):
        return result
    capture = native.load(root, item["team_report"])
    body = native.load(root, capture["response"])
    retrieved = stamp(capture["retrieved_at_utc"])
    result.update(capture_age_seconds=(cutoff - retrieved).total_seconds(),
                  capture_current=dt.timedelta(0) <= cutoff - retrieved <= native.CAPTURE_TTL,
                  raw_sha256=capture["response"]["sha256"])
    for side in SIDES:
        groups = [g for g in (body.get("injuries") or []) if str(g["team"]["id"]) == str(event[side + "_id"])]
        if len(groups) != 1 or not isinstance(groups[0].get("injuries"), list):
            result[side] = {"status": "TEAM_MISSING_OR_INVALID"}
            continue
        rows = groups[0]["injuries"]
        counts = Counter()
        for row in rows:
            try:
                issued = stamp(row.get("date"))
            except (AttributeError, ValueError):
                counts["undated"] += 1
                continue
            if issued > retrieved:
                counts["after_retrieval"] += 1
            elif cutoff - issued > native.REPORT_TTL:
                counts["expired_at_cutoff"] += 1
            elif tip - issued > native.REPORT_TTL:
                counts["expires_before_tip"] += 1
            else:
                counts["current_at_tip"] += 1
        result[side] = {"status": "LISTED" if rows else "EMPTY_UNKNOWN", "clock_counts": dict(counts)}
    return result


def audit(root, bundle, sources):
    cutoff = stamp(bundle["evaluated_utc"])
    items = bundle["events"]
    require(bundle["league"] == "nba" and all(eid == v["event"]["event_id"] for eid, v in items.items()),
            "NBA_BUNDLE_IDENTITY")
    diagnostics = {}
    for eid, item in items.items():
        try:
            diagnostics[eid] = native_clocks(root, item, cutoff)
        except (AttributeError, TypeError, KeyError, ValueError, OSError) as exc:
            diagnostics[eid] = dict(status="UNVERIFIED_NATIVE_RECORD", reason=str(exc))
    try:
        result = official(root, sources, cutoff, items)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        result = dict(status="UNVERIFIED_REPORT", reason=str(exc))
    return dict(schema="sports.nba_availability_audit.v1", cutoff_utc=cutoff.isoformat(),
                sources=sources, official=result, native_clocks=diagnostics,
                numerical_use=False, fit_supplied="fit" in bundle, action_authority=False)


def retain(root, bundle, sources):
    path = root / "nba-official.json"
    write_once(path, audit(root, bundle, sources))
    return {"path": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}


def replay(root):
    bundle = json.loads((root / "bundle.json").read_bytes())
    saved = native.load(root, bundle["official_availability"])
    require(saved == audit(root, bundle, saved["sources"]), "NBA_AVAILABILITY_REPLAY")
    if "roster" in saved["sources"]:
        from scripts.nba_availability_readiness import verify_stage
        verify_stage(root, saved)
    return saved


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    print(json.dumps(replay(parser.parse_args().root), sort_keys=True))
