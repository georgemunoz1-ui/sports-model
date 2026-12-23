"""Bind an empty NHL provider census to the same attempt's official dated score feed."""
import datetime as dt
from pathlib import Path

from scripts import source_workflow as sw


def zero_game_week(data, day):
    """Reject a silent games array, conflicting counts and the wrong league date."""
    counts = {}
    for item in data["gameWeek"]:
        date, n = item["date"], item["numberOfGames"]
        if date in counts or type(n) is not int or n < 0:
            raise ValueError("NHL_WEEK_COUNTS")
        counts[date] = n
    if data["currentDate"] != day or counts.get(day) != 0 or data["games"] != []:
        raise ValueError("NHL_OFFICIAL_NOT_EMPTY")
    return counts


def proof(operational: Path, day, cutoff, identity, captured):
    """Replay the operational receipt, scan, publisher and raw bytes before granting a zero."""
    date = dt.date.fromisoformat(day)
    route = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard?dates={:%Y%m%d}&limit=1000"
    expected = {route.format(date + dt.timedelta(days=i)) for i in (-1,0,1)}
    if (len(captured) != 3 or {r["url"] for r in captured} != expected or
            any(r["url"] != r.get("final_url") for r in captured)):
        raise ValueError("NHL_PROVIDER_BINDING")
    base = operational.parent.parent
    root = operational.parent / "source-checks"
    hashes = sw.read(base / "stage_manifest.json")
    raw_receipt = base / "stage_receipt.json"
    rec = sw.read(raw_receipt)
    scan = sw.scanner.digest(root / "scan.json")
    if (hashes["stage_receipt.json"] != sw.scanner.digest(raw_receipt)
            or rec["schema"] != "sports.daily_card_stage.v1" or rec["stage"] != "raw-operational"
            or rec["status"] != "ACQUIRED" or rec["date"] != day or rec["action_authority"] is not False
            or rec["schedule_scan_sha256"] != scan or hashes[day + "/source-checks/scan.json"] != scan
            or any(rec[key] != value for key, value in identity.items() if value is not None)):
        raise ValueError("NHL_OPERATIONAL_BINDING")
    report = sw.check_stage(root, day, "schedule")
    page, = (x for x in report["sources"] if x["league"] == "NHL")
    retrieved = sw.schedules.clock(page["retrieved_utc"])
    if not (page["status"] == "NO_MATCHED_FIXTURES" and page["events"] == [] and page["date_et"] == day
            and page["url"] == page["final_url"] == sw.schedules.routes(date)["NHL"]
            and page["http"] == 200 and page["file"] == "NHL.raw" and page["historical_only"] is False
            and cutoff - retrieved <= dt.timedelta(hours=6)
            and sw.schedules.clock(rec["started_at_utc"]) <= retrieved
            <= sw.schedules.clock(rec["finished_at_utc"]) <= cutoff):
        raise ValueError("NHL_OFFICIAL_RECEIPT")
    counts = zero_game_week(sw.read(root / "schedule/NHL.raw"), day)
    return dict(league="NHL", date_et=day, game_count=counts[day], url=page["url"],
                sha256=page["sha256"], retrieved_utc=page["retrieved_utc"],
                scan_sha256=scan, operational_receipt_sha256=hashes["stage_receipt.json"])
