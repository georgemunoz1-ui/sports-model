"""Audit the official 2027 MLS Sprint regular season on one Pacific date.

MLS lists 30 clubs, each playing seven home and seven away matches. Check
these counts before accepting any day from the rolling, mixed-competition
index. Nothing here establishes schedule completeness or original availability.
https://www.mlssoccer.com/2027mlssprintseason/news/2027-mls-sprint-season-schedule-unveiled
"""
import argparse
from collections import Counter
import datetime as dt
from hashlib import sha256
from http.client import HTTPException
import json
from pathlib import Path
import re
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")
FIRST, LAST = dt.date(2027, 2, 19), dt.date(2027, 5, 8)
SEASON = "MLS-SEA-0002KB"
REGULAR = "MLS-COM-000001"
URL = "https://dapi.mlssoccer.com/v2/content/en-us/matches?$limit=100&$skip="
MAX_PAGES, MAX_BYTES = 5, 2_000_000
MATCHES = 30 * 7


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _download(url):
    request = Request(url, headers={"User-Agent": "sports-model-research/1"})
    with build_opener(_NoRedirect()).open(request, timeout=12) as response:
        if response.status != 200 or response.url != url:
            raise ValueError("MLS_ROUTE")
        return response.read(MAX_BYTES + 1)


def _page(body):
    data = json.loads(body)
    items = data["items"]
    if data["meta"]["apiVersion"] != "2.0" or not isinstance(items, list) or len(items) > 100:
        raise ValueError("MLS_PAGE")
    for item in items:
        f = item["fields"]
        if f.get("seasonSportecId") != SEASON or f.get("competitionSportecId") != REGULAR:
            continue
        if (item["entityCode"] != "match" or f["matchType"] != "Regular"
                or f["leagueMatchTitle"] != "2027 MLS Sprint Season"):
            raise ValueError("MLS_COMPETITION")
        event, away, home = f["sportecId"], f["awayClubSportecId"], f["homeClubSportecId"]
        if (not re.fullmatch(r"MLS-MAT-[0-9A-Z]{6}", event) or away == home
                or not all(re.fullmatch(r"MLS-CLU-[0-9A-Z]{6}", t) for t in (away, home))):
            raise ValueError("MLS_IDENTITY")
        start = dt.datetime.fromisoformat(f["matchDateTime"])
        if start.utcoffset() != dt.timedelta(0) or type(f["isTimeTBD"]) is not bool:
            raise ValueError("MLS_CLOCK")
        date = start.astimezone(PACIFIC).date()
        if not FIRST <= date <= LAST or not item["slug"].endswith(date.strftime("-%m-%d-%Y")):
            raise ValueError("MLS_DATE")
        yield date, dict(provider_id=event, away=away, home=home,
                         start_utc=None if f["isTimeTBD"] else start.isoformat())


def _report(day):
    return dict(schema="research.mls_sprint.v1", league="MLS", season_id=SEASON, date_pt=day,
                status="OUT_OF_SCOPE", forecast_input=False, action_authority=False, schedule_complete=None,
                parser_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), pages=[], events=[], held=[])


def _collect(day, folder, report, replay=None):
    target = dt.date.fromisoformat(day)
    if not FIRST <= target <= LAST:
        return
    home, away = Counter(), Counter()
    identities, pairs = set(), set()
    selected, held = [], []
    for index in range(MAX_PAGES):
        # Query parameters advertised by the feed. Never follow a provider URL.
        url, name = URL + str(100 * index), f"page-{index}.json"
        path = folder / name
        if replay is None:
            raw = _download(url)
            captured = dt.datetime.now(dt.timezone.utc).isoformat()
        else:
            if path.is_symlink() or path.stat().st_size > MAX_BYTES:
                raise ValueError("MLS_RAW")
            raw = path.read_bytes()
            captured = replay[index]["retrieved_utc"]
            if dt.datetime.fromisoformat(captured).utcoffset() != dt.timedelta(0):
                raise ValueError("MLS_RECEIPT_CLOCK")
        if len(raw) > MAX_BYTES:
            raise ValueError("MLS_RESPONSE_LIMIT")
        if replay is None:
            with path.open("xb") as out:
                out.write(raw)
        digest = sha256(raw).hexdigest()
        report["pages"].append(dict(url=url, file=name, sha256=digest, retrieved_utc=captured))
        for date, event in _page(raw):
            event_id = event["provider_id"]
            pair = frozenset((event["home"], event["away"]))
            if event_id in identities or pair in pairs:
                raise ValueError("MLS_DUPLICATE")
            identities.add(event_id)
            pairs.add(pair)
            home[event["home"]] += 1
            away[event["away"]] += 1
            if date == target:
                event.update(url=url, sha256=digest)
                if event["start_utc"] is None:
                    held.append(dict(event, reason="TIME_UNCONFIRMED"))
                else:
                    selected.append(event)
        if len(identities) >= MATCHES:
            break
    if len(identities) != MATCHES or len(home) != 30 or home != away or set(home.values()) != {7}:
        raise ValueError("MLS_SEASON_COUNTS")
    report.update(status="TIME_UNCONFIRMED" if held else "PARSED" if selected else "NO_MATCHED_FIXTURES",
                  events=sorted(selected, key=lambda x: (x["start_utc"], x["provider_id"])), held=held)


def acquire(day: str, root: Path) -> dict:
    """Retain one acquisition under root/mls-schedule. Never overwrite a receipt."""
    folder = root / "mls-schedule"
    folder.mkdir(parents=True, exist_ok=False)
    report = _report(day)
    try:
        _collect(day, folder, report)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, OverflowError, AttributeError) as exc:
        report.update(status="FAILED", error=str(exc)[:160])
    with (folder / "report.json").open("x") as out:
        json.dump(report, out, sort_keys=True, allow_nan=False)
    return report


def verify(day: str, root: Path) -> dict:
    """Replay nonfailed captures locally. Receipt times are self-reported."""
    folder = root / "mls-schedule"
    claimed = json.loads((folder / "report.json").read_bytes())
    if claimed["status"] == "FAILED" or not isinstance(claimed.get("pages"), list):
        raise ValueError("MLS_CAPTURE_FAILED")
    actual = _report(day)
    _collect(day, folder, actual, replay=claimed["pages"])
    if actual != claimed:
        raise ValueError("MLS_REPLAY")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=dt.date.fromisoformat, required=True, help="Pacific date")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = (verify if args.verify else acquire)(args.date.isoformat(), args.output)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "PARSED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
