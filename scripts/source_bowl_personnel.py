"""Non-scoring bowl personnel observations. No injury, snap-share or starter imputation."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import html
from http.client import HTTPException
from pathlib import Path
import re
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from scripts import daily_card_workflow as daily
from scripts.recovery_capture import digest, write_once

INDEX = daily.ROOT / "data/cfb/reviewed_bowl_notes_2026.json"
DIRECTORY = "https://www.ourlads.com/ncaa-football-depth-charts/"
PREFIX = "cfb_bowl/"
ET = ZoneInfo("America/New_York")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _get(root, name, url):
    rec = dict(name=PREFIX+name, url=url, requested_at_utc=daily.now().isoformat(),
               status="FAILED", provider_publication_utc=None)
    try:
        limit = 16_000_000 if name.endswith(".pdf") else 1_000_000
        req = Request(url, headers={"User-Agent": "sports-model-evidence-capture/1.0"})
        with build_opener(_NoRedirect()).open(req, timeout=12) as response:
            if response.url != url or response.status != 200:
                raise ValueError("BOWL_ROUTE")
            raw = response.read(limit+1)
        rec.update(retrieved_at_utc=daily.now().isoformat(), final_url=url, http_status=200)
        if not 0 < len(raw) <= limit:
            raise ValueError("BOWL_SIZE")
        path = "binary/" + rec["name"]
        write_once(root / path, raw)
        rec.update(path=path, sha256=digest(raw), status="CAPTURED")
    except (OSError, ValueError, HTTPException) as exc:
        rec["error"] = str(exc)[:140]
    return rec


def _directory(raw):
    rows = re.findall(r"class='ncaa-tm-school'>([^<]+)</div><div class='ncaa-tm-nick'>([^<]+)"
                      r"</div><div class='ncaa-tm-links'><a href='depth-chart.aspx[?]s=([a-z0-9-]+)&id=([0-9]+)'>",
                      raw.decode())
    entries = {}
    for team, mascot, slug, code in rows:
        entries.setdefault(html.unescape(team), set()).add(
            (html.unescape(mascot), DIRECTORY + "depth-chart/" + slug + "/" + code))
    return {team: next(iter(choices)) for team, choices in entries.items() if len(choices) == 1}


def _notes(event, team):
    matches = [r for r in daily.read(INDEX)
               if r["event_id"] == event["event_id"] and r["team_id"] == team
               and r["start_utc"] == event["start_time_utc"]
               and all(r[k] == event[k] for k in ("home_id", "away_id", "venue_id"))]
    return matches[0] if len(matches) == 1 else None


def capture(root, slate, binaries):
    """Only acquire same-day, scheduled, prestart neutral FBS postseason evidence."""
    import pandas as pd
    source, = [row for row in binaries if row["name"] == "cfb_current.parquet"]
    if source["status"] != "CAPTURED":
        return []
    path = root / "binary/cfb_current.parquet"
    if daily.digest(path) != source["sha256"]:
        raise ValueError("BOWL_SCHEDULE_DIGEST")
    candidates = []
    for row in pd.read_parquet(path).to_dict("records"):
        if (row["season_type"] != "postseason" or row["completed"] is not False
                or row["start_time_tbd"] is not False or row["neutral_site"] is not True
                or row["home_division"] != "fbs" or row["away_division"] != "fbs"
                or not all(type(row[k]) is int and row[k] > 0 for k in ("game_id", "home_id", "away_id"))):
            continue
        kick = daily.instant(row["start_date"])
        if kick.astimezone(daily.PACIFIC).date() != slate or kick <= daily.now():
            continue
        candidates.append(dict(row, event_id="CFB:"+str(row["game_id"]), start_time_utc=kick.isoformat()))
    if not candidates:
        return []
    directory = _get(root, "directory.html", DIRECTORY)
    teams = {}
    if directory["status"] == "CAPTURED":
        teams = _directory((root / directory["path"]).read_bytes())
    requests = {}
    for row in candidates:
        for side in ("away", "home"):
            team_id = row[side+"_id"]
            team = row[side+"_team"]
            name = f"{row['game_id']}-{team_id}"
            if team in teams:
                requests[name+".html"] = teams[team][1]
            note = _notes(row, team_id)
            if note:
                requests[name+".pdf"] = note["url"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [directory, *pool.map(lambda item: _get(root, *item), requests.items())]


def _one(pattern, text):
    hits = re.findall(pattern, text, flags=re.S)
    if len(hits) != 1:
        raise ValueError("AMBIGUOUS_OR_MISSING_DEPTH_CHART_FIELD")
    return html.unescape(hits[0]).strip()


def _depth(raw, team, mascot, opponent, start, retrieved, season):
    page = raw.decode()
    title = _one(r"<title>([^<]+)</title>", page)
    opp = _one(r'id="ctl00_phContent_hNgOpp"[^>]*>([^<]+)</a>', page)
    stamp = _one(r'id="ctl00_phContent_spNgDate"[^>]*>([^<]+)</span>', page)
    kick = start.astimezone(ET)
    suffix = "th" if 11 <= kick.day <= 13 else {1:"st", 2:"nd", 3:"rd"}.get(kick.day % 10, "th")
    if (title != f"{season} {team} {mascot} Football Depth Chart | Ourlads.com" or opp != opponent
            or stamp != kick.strftime(f"%a. %b %-d{suffix} %-I:%M%p")):
        raise ValueError("DEPTH_MATCHUP_OR_START")
    updated = _one(r'id="ctl00_phContent_DateUpd"[^>]*>Updated: ([^<|]+?) ET [|]', page)
    when = dt.datetime.strptime(updated, "%m/%d/%Y %I:%M%p").replace(tzinfo=ET)
    if when.year < season or not when <= retrieved < start:
        raise ValueError("DEPTH_CLOCK")
    qb = _one(r"<td[^>]*>QB</td>(.*?)</tr>", page)
    match = re.match(r"<td>([0-9]+)</td><td><a href='https://www[.]ourlads[.]com/ncaa-football-depth-charts/"
                     r"player/[a-z0-9-]+/([1-9][0-9]*)'[^>]*>([^<]+)</a>", qb)
    if not match or match[3].count(", ") != 1:
        raise ValueError("DEPTH_QB_MISSING")
    number, pid, name = match.groups()
    return dict(first_listed=" ".join(reversed(name.split(", "))), player_id=pid, jersey=number,
                status="DEPTH_ORDER_ONLY", chart_updated_utc=when.astimezone(daily.UTC).isoformat(),
                chart_age_hours=round((retrieved-when).total_seconds()/3600, 2))


def _read(root, records, name, url, start, end):
    row, = [r for r in records if r["name"] == PREFIX + name]
    if row["status"] != "CAPTURED":
        raise ValueError("SOURCE_CAPTURE_FAILED")
    retrieved = daily.instant(row["retrieved_at_utc"])
    if not (row["url"] == row["final_url"] == url and row["http_status"] == 200
            and row["path"] == "binary/" + PREFIX + name and row["provider_publication_utc"] is None
            and start <= daily.instant(row["requested_at_utc"]) <= retrieved <= end):
        raise ValueError("SOURCE_OR_CLOCK_MISMATCH")
    raw = daily.inside(root, row["path"]).read_bytes()
    if digest(raw) != row["sha256"]:
        raise ValueError("SOURCE_DIGEST_MISMATCH")
    return raw, {k: row[k] for k in ("url", "sha256", "path", "retrieved_at_utc", "provider_publication_utc")}


def inventory(root, detail, events):
    """Replay staged inputs against the hold's own recovery packet and pregame clock."""
    binding = detail.get("recovery_artifact_binding")
    result = dict(index_sha256=daily.digest(INDEX), numerical_model_use=False, verified_starting_qbs=0)
    if not binding or daily.digest(root/"report.json") != binding["report_sha256"]:
        return dict(result, status="RECOVERY_REPORT_UNVERIFIED")
    report = daily.read(root / "report.json")
    start = daily.instant(binding["started_at_utc"])
    end = daily.instant(report["created_at_utc"])
    if not start <= end <= daily.instant(detail["evaluated_at_utc"]):
        return dict(result, status="RECOVERY_CLOCK_UNVERIFIED")

    def read(name, url):
        return _read(root, report["binary_sources"], name, url, start, end)

    teams = {}
    errors = (KeyError, ValueError, TypeError, OSError, AttributeError)
    try:
        raw, result["directory"] = read("directory.html", DIRECTORY)
        teams = _directory(raw)
        if not teams:
            raise ValueError("DIRECTORY_UNPARSED")
    except errors as exc:
        result["directory_failure"] = str(exc)[:120]
    for event in events:
        kick = daily.instant(event["start_time_utc"])
        if event["status"] != "SCORING_PRIORS_ONLY" or end >= kick:
            continue
        event["personnel"] = {}
        for side, other in (("away", "home"), ("home", "away")):
            tid = event[side+"_id"]
            name = event["event_id"].split(":")[1] + "-" + str(tid)
            context = dict(qb_verified=False, optouts_verified=False, portal_verified=False,
                           starting_qb_absent=None, offense_absent_share=None, defense_absent_share=None)
            event["personnel"][str(tid)] = context
            note = _notes(event, tid)
            if note:
                try:
                    raw, context["university_receipt"] = read(name+".pdf", note["url"])
                    received = daily.instant(context["university_receipt"]["retrieved_at_utc"])
                    if not (raw.startswith(b"%PDF-") and digest(raw) == note["sha256"]
                            and daily.instant(note["pdf_created_utc"]) <= daily.instant(note["first_retrieved_utc"])
                            <= received < kick):
                        raise ValueError("DOCUMENT_REVIEW_REQUIRED")
                    context["university_note"] = note
                except errors as exc:
                    context["university_error"] = str(exc)[:120]
            else:
                context["university_error"] = "NO_REVIEWED_DOCUMENT"
            try:
                if event[side] not in teams:
                    raise ValueError("DIRECTORY_MATCH_UNVERIFIED")
                mascot, url = teams[event[side]]
                raw, context["depth_receipt"] = read(name+".html", url)
                retrieved = daily.instant(context["depth_receipt"]["retrieved_at_utc"])
                context["depth"] = _depth(raw, event[side], mascot, event[other], kick, retrieved, detail["season"])
            except errors as exc:
                context["depth_error"] = str(exc)[:120]
            if "university_note" not in context or "depth" not in context:
                context["qb_comparison"] = "PARTIAL_OR_MISSING"
            elif note["qb_role"] in {"OR_LIST", "SEASON_REFERENCE_ONLY"}:
                context["qb_comparison"] = note["qb_role"]
            elif context["depth"]["first_listed"] != note["qbs"][0]:
                context["qb_comparison"] = "DEPTH_ORDER_CONFLICT"
            else:
                context["qb_comparison"] = "FIRST_LISTED_AGREES_ONLY"
    contexts = [c for e in events for c in e.get("personnel", {}).values()]
    return dict(result, status="OBSERVATIONS_ONLY", teams=len(contexts),
                university_notes=sum("university_note" in c for c in contexts),
                depth_charts=sum("depth" in c for c in contexts),
                depth_order_conflicts=sum(c["qb_comparison"] == "DEPTH_ORDER_CONFLICT" for c in contexts),
                named_reports=sum(len(c.get("university_note", {}).get("reports", [])) for c in contexts))
