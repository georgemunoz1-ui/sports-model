"""Season-bound league schedule and historical WNBA availability inventory.

The public schedule page selects the season explicitly. The rolling CDN can
already be showing next year's schedule. The incident archive is separate
from the six rolling obligations. No ledger, credit or forecast writes.
"""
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

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
# Full regular season only. Cups, exhibitions and playoffs are separate.
# Keep distinct calendar checks because the two seasons differ in length.
HOME_DATES = {2026: 22, 2027: 25}


def schedule_url(year: int) -> str:
    if type(year) is not int or not 1000 <= year <= 9999:
        raise ValueError("WNBA_UNREVIEWED_SEASON")
    return f"https://www.wnba.com/api/schedule?season={year}&regionId=1"


def _start(game):
    stamp = dt.datetime.fromisoformat(game["gameDateTimeUTC"].replace("Z", "+00:00"))
    if stamp.utcoffset() != dt.timedelta(0):
        raise ValueError("WNBA_UTC_CLOCK")
    return stamp


def parse_schedule(raw: bytes, year: int) -> dict:
    """Return the checked leagueSchedule, including nonregular games."""
    if type(year) is not int or year not in HOME_DATES:
        raise ValueError("WNBA_UNREVIEWED_SEASON")
    data = json.loads(raw)["leagueSchedule"]
    if data["leagueId"] != "10" or data["seasonYear"] != str(year):
        raise ValueError("WNBA_LEAGUE_OR_SEASON")
    home, away = Counter(), Counter()
    identifiers, occupied, codes, teams = set(), set(), {}, {}
    for block in data["gameDates"]:
        for game in block["games"]:
            gid = game["gameId"]
            if (not isinstance(gid, str) or gid in identifiers
                    or not re.fullmatch(f"10[1-5]{year % 100:02d}[0-9]{{5}}", gid)):
                raise ValueError("WNBA_GAME_ID")
            identifiers.add(gid)
            regular = gid.startswith("102")
            if regular != (game["seasonType"] == "Regular Season"):
                raise ValueError("WNBA_COMPETITION")
            local = _start(game).astimezone(ET)
            # This field contains Eastern wall time with a literal Z suffix.
            if (local.year != year or game["gameDateTimeEst"] != local.strftime("%Y-%m-%dT%H:%M:%SZ")
                    or block["gameDate"] != local.strftime("%m/%d/%Y 00:00:00")):
                raise ValueError("WNBA_DATE_OR_CLOCK")
            expected_code = local.strftime("%Y%m%d/")
            for side, counts in (("awayTeam", away), ("homeTeam", home)):
                team = game[side]
                tid, code = team["teamId"], team["teamTricode"]
                if (type(tid) is not int or tid <= 0 or not isinstance(code, str)
                        or not re.fullmatch("[A-Z]{3}", code) or (local.date(), tid) in occupied):
                    raise ValueError("WNBA_TEAM_ID")
                occupied.add((local.date(), tid))
                expected_code += code
                if regular:
                    if codes.setdefault(code, tid) != tid or teams.setdefault(tid, code) != code:
                        raise ValueError("WNBA_TEAM_CONFLICT")
                    counts[tid] += 1
            if game["gameCode"] != expected_code:
                raise ValueError("WNBA_MATCHUP")
    expected = HOME_DATES[year]
    if len(home) != 15 or home != away or set(home.values()) != {expected}:
        raise ValueError("WNBA_REGULAR_CENSUS")
    return data


def schedule_events(raw: bytes, day: dt.date):
    """Yield provider IDs and scheduled UTC instants on the Eastern day."""
    for block in parse_schedule(raw, day.year)["gameDates"]:
        for game in block["games"]:
            start = _start(game)
            if start.astimezone(ET).date() != day:
                continue
            # Final rescheduled games can legitimately retain a postponement flag.
            if (type(game["gameStatus"]) is not int or game["gameStatus"] not in (1, 2, 3)
                    or game["gameStatus"] != 3 and game["postponedStatus"] != "N"
                    or re.search(r"TBD|postponed|cancell?ed|suspended", game["gameStatusText"], re.I)):
                raise ValueError("WNBA_UNCONFIRMED_START")
            yield game["gameId"], game["awayTeam"]["teamId"], game["homeTeam"]["teamId"], start


# Audit the original incident and the adjacent rolling slates independently.
# Do not assign the team/event pairs below to any ordinal recovery slot.
_ARCHIVE = "https://ak-static.cms.nba.com/referee/wnba_injury/"
_FIRST = dt.date(2026, 8, 25)
_LAST = dt.date(2026, 8, 30)
_MAX = 4_000_000


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _download(url):
    request = Request(url, headers={"User-Agent": "sports-model-research/1"})
    with build_opener(_NoRedirect()).open(request, timeout=15) as response:
        if response.status != 200 or response.url != url:
            raise ValueError("WNBA_ROUTE")
        raw = response.read(_MAX + 1)
        if not 0 < len(raw) <= _MAX:
            raise ValueError("WNBA_SIZE")
    return raw


def _pdf_text(raw, expected):
    """Verify the edition before using its text in the incident or prospective audit."""
    if not raw.startswith(b"%PDF-"):
        raise ValueError("WNBA_PDF")
    info = subprocess.check_output(["pdfinfo", "-isodates", "-"], input=raw, timeout=10).decode()
    stamp = re.search(r"^CreationDate:\s+(\S+)", info, re.M)
    if not stamp:
        raise ValueError("WNBA_DOCUMENT_CLOCK")
    created = dt.datetime.fromisoformat(stamp[1].replace("Z", "+00:00"))
    if created.utcoffset() is None or not expected <= created < expected + dt.timedelta(minutes=1):
        raise ValueError("WNBA_DOCUMENT_CLOCK")
    text = subprocess.check_output(["pdftotext", "-layout", "-", "-"], input=raw, timeout=10).decode()
    if set(re.findall(r"Injury Report:\s+([^\n]+)", text)) != {expected.strftime("%m/%d/%y %I:%M %p")}:
        raise ValueError("WNBA_REPORT_HEADER")
    return text, created.astimezone(UTC).isoformat()


def _sections(text, game):
    """Restrict each name to the exact game date and matchup, even across pages."""
    local = _start(game).astimezone(ET)
    away, home = game["awayTeam"], game["homeTeam"]
    matchup = away["teamTricode"] + "@" + home["teamTricode"]
    current_day = current_time = None
    lines = []
    active = False
    for line in text.splitlines():
        if m := re.match(r"^\s*(\d{2}/\d{2}/\d{4})\s", line):
            current_day, current_time = m[1], None
        if m := re.search(r"(\d{2}:\d{2}) \(ET\)", line):
            current_time = m[1]
        if m := re.search(r"\b([A-Z]{3}@[A-Z]{3})\b", line):
            active = m[1] == matchup and current_day == local.strftime("%m/%d/%Y")
            if active and (lines or current_time != local.strftime("%I:%M")):
                raise ValueError("WNBA_MATCHUP_CLOCK")
        if active:
            lines.append(line)
    if not lines:
        raise ValueError("WNBA_REPORT_MATCHUP")
    text = "\n".join(lines)
    labels = [t["teamCity"] + " " + t["teamName"] for t in (away, home)]
    for team, label, other in ((away, labels[0], labels[1]), (home, labels[1], labels[0])):
        status = "TEAM_OMITTED"
        if label in text:
            section = text.split(label, 1)[1].split(other, 1)[0]
            if "NOT YET SUBMITTED" in section:
                status = "NOT_SUBMITTED"
            elif re.search(r"\s(?:Out|Available|Doubtful|Questionable|Probable)\s", section):
                status = "ARCHIVE_SECTION_ONLY"
            else:
                status = "UNRESOLVED_SECTION"
        yield dict(event_id=game["gameId"], team_id=str(team["teamId"]), team=team["teamTricode"],
                   date_et=str(local.date()), matchup=matchup, tip_utc=_start(game).isoformat(),
                   status=status)


def archive(folder: Path, verify=False):
    """Capture or replay T-15 league reports. A late capture never earns credit."""
    receipt = folder/"report.json"
    if verify:
        saved = json.loads(receipt.read_bytes())
    else:
        folder.mkdir(parents=True, exist_ok=False)
    files, sections = {}, []

    def source(name, url):
        path = folder/name
        if verify:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX:
                raise ValueError("WNBA_SOURCE_FILE")
            raw = path.read_bytes()
            captured = dt.datetime.fromisoformat(saved["files"][name]["retrieved_utc"])
            if captured.utcoffset() != dt.timedelta(0) or captured > dt.datetime.now(UTC):
                raise ValueError("WNBA_RETRIEVAL_CLOCK")
        else:
            raw = _download(url)
            captured = dt.datetime.now(UTC)
            with path.open("xb") as f:
                f.write(raw)
        files[name] = dict(url=url, retrieved_utc=captured.isoformat(), sha256=sha256(raw).hexdigest())
        if verify and files[name] != saved["files"][name]:
            raise ValueError("WNBA_SOURCE_RECEIPT")
        return raw, captured

    raw, _ = source("schedule.json", schedule_url(_FIRST.year))
    league = parse_schedule(raw, _FIRST.year)
    games = [g for block in league["gameDates"] for g in block["games"]
             if _FIRST <= _start(g).astimezone(ET).date() <= _LAST and g["seasonType"] == "Regular Season"]
    if not games:
        raise ValueError("WNBA_ARCHIVE_EMPTY")
    documents = {}
    for game in games:
        tip = _start(game)
        expected = tip.astimezone(ET) - dt.timedelta(minutes=15)
        name = expected.strftime("Injury-Report_%Y-%m-%d_%I_%M%p.pdf")
        if name not in documents:
            body, retrieved = source(name, _ARCHIVE + name)
            text, created = _pdf_text(body, expected)
            documents[name] = text, created, retrieved
        text, created, retrieved = documents[name]
        if not dt.datetime.fromisoformat(created) < tip < retrieved:
            raise ValueError("WNBA_ARCHIVE_CLOCK")
        sections.extend(dict(row, document=name, pdf_created_utc=created) for row in _sections(text, game))
    report = dict(schema="research.wnba_availability_archive.v1", files=files, sections=sections,
                  counts=dict(Counter(row["status"] for row in sections)), games=len(games),
                  ordinal_bindings=[], credited_units=0, forecast_input=False,
                  grading_eligible=False, action_authority=False)
    if verify:
        if report != saved:
            raise ValueError("WNBA_ARCHIVE_REPLAY")
    else:
        with receipt.open("x") as f:
            json.dump(report, f, sort_keys=True, indent=2)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--verify", action="store_true", help="Replay existing files without network access")
    args = parser.parse_args()
    result = archive(args.output, args.verify)
    print(json.dumps({k: v for k, v in result.items() if k not in {"files", "sections"}}, indent=2))
