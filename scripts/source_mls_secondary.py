"""Independent historical MLS 2026 Bet365 closing lines. Never a live board.

Football-Data publishes wall times without an explicit zone. Use London as a
diagnostic day conversion only, retaining the source clock and DST ambiguity.
MLS publishes an exact UTC time for the Cup final. The gap between league
seasons makes no assertion about friendlies, other competitions or schedules.
"""
from collections import Counter
import csv
import datetime as dt
from hashlib import sha256
from http.client import HTTPException
import io
import json
import math
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
PT = ZoneInfo("America/Los_Angeles")
UK = ZoneInfo("Europe/London")
BEGIN, DECISION, FINAL, NEXT = (dt.date.fromisoformat(s) for s in
                               ("2026-02-21", "2026-11-07", "2026-12-18", "2027-02-19"))
LAST = "2026-12-19T02:00:00Z"
LIMIT = 2_000_000
# Pin only the reviewed 2026 identity/clock/closing columns. Later MLS rows
# and results are irrelevant. A provider correction requires a new review.
PROJECTION = "2d96b5e9d7a7caba13ae95314a7d5720d2810edf6aa6eacafbe49627515d5dbc"
MLS = "https://www.mlssoccer.com/"
SOURCES = {
    "rules.html": (MLS + "news/2026-mls-competition-guidelines",
                   ("Each of the 30 MLS clubs will play 34 matches in the MLS Regular Season, 17 at home and 17 away.",)),
    "season.html": (MLS + "news/mls-unveils-2026-regular-season-schedule",
                    ("MLS is Back weekend: Feb. 21-22", "Decision Day: Nov. 7")),
    "cup.html": (MLS + "competitions/mls-cup-playoffs/2026/matches/vanvsne-12-18-2026/",
                 ('"sportecId":"MLS-MAT-000ABL","matchDateTime":"' + LAST + '","isTimeTBD":false',
                  '"seasonSportecId":"MLS-SEA-0001KA"', '"competitionSportecId":"MLS-COM-000002"',
                  '"leagueMatchTitle":"MLS Cup presented by Audi"')),
    "sprint.html": (MLS + "2027mlssprintseason/news/2027-mls-sprint-season-schedule-unveiled",
                    ("The 2027 MLS Sprint Season regular season will unfold from February 19 to May 8.",)),
    "notes.txt": ("https://football-data.co.uk/notes.txt",
                  ("Time = Time of match kick off", "B365CH = closing Bet365 home win odds",
                   "B365D = Bet365 draw odds", "B365A = Bet365 away win odds")),
    "USA.csv": ("https://football-data.co.uk/new/USA.csv", ()),
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _now():
    return dt.datetime.now(UTC)


def _download(url):
    request = Request(url, headers={"User-Agent": "sports-model-research/1"})
    with build_opener(_NoRedirect()).open(request, timeout=8) as response:
        if response.status != 200 or response.url != url:
            raise ValueError("MLS_SECONDARY_ROUTE")
        return response.read(LIMIT + 1)


def _table(raw, day):
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    fields = ("Date", "Time", "Home", "Away", "B365CH", "B365CD", "B365CA")
    if not rows.fieldnames or any(rows.fieldnames.count(k) != 1 for k in ("Country", "League", "Season", *fields)):
        raise ValueError("MLS_SECONDARY_COLUMNS")
    home, away = Counter(), Counter()
    occupied, projection, events = set(), [], []
    playoff_clubs = set()
    playoffs = finals = ambiguous = 0
    for row in rows:
        if row["Season"] != "2026":
            continue
        if row["Country"] != "USA" or row["League"] != "MLS" or None in row:
            raise ValueError("MLS_SECONDARY_COMPETITION")
        projection.append([row[k] for k in fields])
        wall = row["Date"] + " " + row["Time"]
        local = dt.datetime.strptime(wall, "%d/%m/%Y %H:%M").replace(tzinfo=UK)
        utc = local.astimezone(UTC)
        date = utc.astimezone(PT).date()
        repeated = local.utcoffset() != local.replace(fold=1).utcoffset()
        ambiguous += int(repeated)
        if not BEGIN <= date <= FINAL or local != utc.astimezone(UK):
            raise ValueError("MLS_SECONDARY_DATE")
        h, a = row["Home"], row["Away"]
        if not h or not a or h == a or (date, h) in occupied or (date, a) in occupied:
            raise ValueError("MLS_SECONDARY_TEAMS")
        occupied.update(((date, h), (date, a)))
        if date <= DECISION:
            home[h] += 1
            away[a] += 1
        else:
            playoffs += 1
            playoff_clubs.update((h, a))
        if date == FINAL:
            final_time = dt.datetime.fromisoformat(LAST.replace("Z", "+00:00"))
            if (h, a, utc) != ("Vancouver Whitecaps", "New England Revolution", final_time):
                raise ValueError("MLS_SECONDARY_FINAL")
            finals += 1
        prices = [float(row[k]) for k in fields[4:]]
        if any(not math.isfinite(p) or p <= 1 for p in prices):
            raise ValueError("MLS_SECONDARY_PRICE")
        if date == day:
            events.append(dict(home=h, away=a, source_kickoff=wall, ambiguous_clock=repeated,
                               estimated_utc=None if repeated else utc.isoformat(),
                               decimal=dict(zip(("home", "draw", "away"), prices))))
    if (len(home) != 30 or home != away or set(home.values()) != {17}
            or playoffs != 28 or finals != 1 or not playoff_clubs.issubset(home)):
        raise ValueError("MLS_SECONDARY_CENSUS")
    digest = sha256(json.dumps(sorted(projection)).encode()).hexdigest()
    if digest != PROJECTION:
        raise ValueError("MLS_SECONDARY_CHANGED")
    return dict(regular_games=sum(home.values()), playoff_games=playoffs, closing_triplets=len(projection),
                ambiguous_clocks=ambiguous, projection_sha256=digest, events=events)


def _report(day):
    return dict(schema="research.mls_secondary.v1", league="MLS", season=2026, date_pt=day,
                status="OUT_OF_SCOPE", sources=[], events=[], book="Bet365", market="1X2_CLOSING_ONLY",
                assumed_zone="Europe/London", quote_time_utc=None, diagnostic_only=True, live_eligible=False,
                forecast_input=False, action_authority=False, schedule_complete=None,
                settlement_verified=False, publisher="Football-Data",
                parser_sha256=sha256(Path(__file__).read_bytes()).hexdigest())


def _collect(day, folder, report, replay=None):
    target = dt.date.fromisoformat(day)
    if day != target.isoformat():
        raise ValueError("MLS_SECONDARY_DAY")
    if not BEGIN <= target < NEXT:
        return
    previous = dt.datetime(2026, 12, 20, tzinfo=UTC)
    for i, (name, (url, checks)) in enumerate(SOURCES.items()):
        path = folder / name
        if replay is None:
            raw = _download(url)
            stamp = _now().isoformat()
        else:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
                raise ValueError("MLS_SECONDARY_PATH")
            raw = path.read_bytes()
            stamp = replay[i]["retrieved_utc"]
        if not 0 < len(raw) <= LIMIT:
            raise ValueError("MLS_SECONDARY_SIZE")
        clock = dt.datetime.fromisoformat(stamp)
        if clock.utcoffset() != dt.timedelta(0) or not previous <= clock <= _now():
            raise ValueError("MLS_SECONDARY_RECEIPT")
        previous = clock
        if replay is None:
            with path.open("xb") as out:
                out.write(raw)
        report["sources"].append(dict(file=name, url=url, retrieved_utc=stamp, sha256=sha256(raw).hexdigest()))
        if not all(check.encode() in raw for check in checks):
            raise ValueError("MLS_SECONDARY_EVIDENCE")
        if name == "USA.csv":
            table = _table(raw, target)
    report.update(table, last_match_utc=LAST, next_season_start_pt=NEXT.isoformat(),
                  status="BETWEEN_SEASONS" if target > FINAL else "HISTORICAL_ONLY")


def acquire(day: str, root: Path) -> dict:
    """Keep one immutable local capture per research root."""
    folder = root / "mls-secondary"
    folder.mkdir(parents=True, exist_ok=False)
    report = _report(day)
    try:
        _collect(day, folder, report)
    except (OSError, HTTPException, ValueError, csv.Error, TypeError, KeyError, OverflowError) as exc:
        report.update(status="FAILED", error=str(exc)[:160])
    with (folder / "report.json").open("x") as out:
        json.dump(report, out, sort_keys=True, allow_nan=False)
    return report


def verify(day: str, root: Path) -> dict:
    """Replay saved bytes offline. Receipt timestamps remain self-reported."""
    folder = root / "mls-secondary"
    path = folder / "report.json"
    if folder.is_symlink() or path.is_symlink() or path.stat().st_size > LIMIT:
        raise ValueError("MLS_SECONDARY_PATH")
    claimed = json.loads(path.read_bytes())
    if (not isinstance(claimed, dict) or claimed.get("status") == "FAILED"
            or not isinstance(claimed.get("sources"), list)):
        raise ValueError("MLS_SECONDARY_CAPTURE_FAILED")
    actual = _report(day)
    try:
        _collect(day, folder, actual, claimed["sources"])
    except (KeyError, IndexError, TypeError, OSError, csv.Error, OverflowError) as exc:
        raise ValueError("MLS_SECONDARY_REPLAY") from exc
    if json.dumps(actual, sort_keys=True) != json.dumps(claimed, sort_keys=True):
        raise ValueError("MLS_SECONDARY_REPLAY")
    return actual
