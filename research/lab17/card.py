"""Dec 17 separate research acquisition and native CBB control, GitHub-hosted only.

This does not call the daily scheduler, isolated study, council, registration,
or grading. The schedule census is a source inventory, never model input.
"""
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
from zoneinfo import ZoneInfo

DAY = dt.date(2026, 12, 17)
PT = ZoneInfo("America/Los_Angeles")
ROOT = Path("out/card")
PIN = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
ROUTES = {
    "NBA": "basketball/nba", "NHL": "hockey/nhl",
    "FBS": "football/college-football", "FCS": "football/college-football",
    "CBB": "basketball/mens-college-basketball", "NFL": "football/nfl",
    "WNBA": "basketball/wnba", "MLB": "baseball/mlb", "MLS": "soccer/usa.1",
}
GROUP = {"FBS": "&groups=80", "FCS": "&groups=81", "CBB": "&groups=50"}


def save(path, obj):
    with path.open("x") as stream:
        json.dump(obj, stream, allow_nan=False, sort_keys=True, indent=2)


def get_schedule(league):
    sources, fixtures, errors = [], {}, []
    for offset in (-1, 0, 1):
        query = (DAY + dt.timedelta(days=offset)).strftime("%Y%m%d")
        url = ("https://site.api.espn.com/apis/site/v2/sports/"
               + ROUTES[league] + "/scoreboard?dates=" + query
               + "&limit=1000" + GROUP.get(league, ""))
        receipt = {"url": url}
        sources.append(receipt)
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                raw = response.read()
                now = dt.datetime.now(dt.UTC)
                if response.status != 200 or not response.url.startswith("https://"):
                    raise ValueError("HTTP_OR_TLS")
                receipt.update(final_url=response.url, source_date=response.headers.get("Date"),
                               retrieved_utc=now.isoformat(), sha256=hashlib.sha256(raw).hexdigest())
            name = league + "-" + query + ".json"
            with (ROOT / "source" / name).open("xb") as stream:
                stream.write(raw)
            receipt["path"] = "source/" + name
            events = json.loads(raw)["events"]
            if not isinstance(events, list) or len(events) >= 1000:
                raise ValueError("UNKNOWN_PAGE_COVERAGE")
            receipt["provider_events"] = len(events)
            for event in events:
                start = dt.datetime.fromisoformat(event["date"])
                if start.tzinfo is None:
                    raise ValueError("NAIVE_START")
                if start.astimezone(PT).date() != DAY:
                    continue
                comp, = event["competitions"]
                status = event["status"]["type"]["name"]
                eid = league + ":" + event["id"]
                row = dict(event_id=eid, sport=league, start_utc=start.isoformat(),
                           start_pacific=start.astimezone(PT).isoformat(),
                           neutral=comp.get("neutralSite"), status=status,
                           pregame=(start > now and status == "STATUS_SCHEDULED"))
                for side in ("home", "away"):
                    team, = [c["team"] for c in comp["competitors"] if c["homeAway"] == side]
                    row[side], row[side + "_id"] = team["displayName"], str(team["id"])
                if eid in fixtures and row != fixtures[eid]:
                    raise ValueError("CONFLICT:" + eid)
                fixtures[eid] = row
        except Exception as exc:
            receipt["failure"] = type(exc).__name__ + ": " + str(exc)
            errors.append(query)
    return dict(sport=league, sources=sources, failed_dates=errors,
                status="INCOMPLETE" if errors else "PROVIDER_CENSUS_ONLY",
                events=sorted(fixtures.values(), key=lambda v: (v["start_utc"], v["event_id"])))


def control():
    code = subprocess.check_output(
        ["git", "-C", "cbb-research", "rev-parse", "HEAD"], text=True).strip()
    if code != PIN:
        raise ValueError("CBB_PIN")
    # Use only the native reconciliation and verifier function. No daily
    # stage command, registration, dispatcher, or schedule-side artifact.
    sys.path.insert(0, str(Path.cwd()))
    from scripts.daily_card_workflow import cbb
    os.environ["DAILY_NATIVE_SCOPE"] = "research_only"
    path = (ROOT / "cbb").resolve()
    path.mkdir()
    try:
        native = cbb(str(DAY), Path("cbb-research").resolve(), path)
    finally:
        if not (path / "inputs/manifest.json").exists():
            subprocess.run([sys.executable, "scripts/cbb_history_capture.py", "--checkout",
                            "cbb-research", "--date", str(DAY), "--inputs", str(ROOT / "history")],
                           check=True)
    receipt = dict(native, shadow_only=True, research_only=True, action_authority=False,
                   registration_eligible=False, official_units=0,
                   run=os.environ["GITHUB_RUN_ID"], commit=os.environ["GITHUB_SHA"])
    save(path / "isolated_control.json", receipt)
    sha = hashlib.sha256((path / "native/card.json").read_bytes()).hexdigest()
    if (receipt["card_sha256"] != sha or receipt["cbb_code_sha"] != PIN
            or receipt["research_only"] is not True or receipt["action_authority"] is not False
            or receipt["registration_eligible"] is not False
            or receipt["status"] not in {"VERIFIED_NATIVE_OUTPUT", "PARTIAL_NATIVE_OUTPUT"}
            or not receipt["verified_event_ids"]):
        raise ValueError("CBB_RECEIPT_HOLD")
    return {"sha256": sha, "status": receipt["status"],
            "verified_event_ids": receipt["verified_event_ids"]}


def main():
    if (os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.getenv("GITHUB_REPOSITORY") != "georgemunoz1-ui/sports-model"
            or dt.datetime.now(PT).date() != DAY):
        raise RuntimeError("HOSTED_DEC17_RESEARCH_ONLY")
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "source").mkdir()
    report = dict(date=str(DAY), run=os.environ["GITHUB_RUN_ID"],
                  attempt=os.environ["GITHUB_RUN_ATTEMPT"], commit=os.environ["GITHUB_SHA"],
                  action_authority=False, official_units=0, market_overlay=False,
                  qualification="NO_PICK", shadow_only=True, release="RED_HOLD")
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        census = [pool.submit(get_schedule, league) for league in ROUTES]
        try:
            report["cbb"] = control()
        except Exception as exc:
            report["cbb"] = dict(status="HOLD", reason=f"{type(exc).__name__}: {exc}")
        report["inventory"] = [job.result() for job in census]
    report["completed_utc"] = dt.datetime.now(dt.UTC).isoformat()
    save(ROOT / "coverage.json", report)
    print("Dec 17 source coverage", [(r["sport"], r["status"], len(r["events"]))
                                     for r in report["inventory"]])
    print("CBB", report["cbb"])
    if report["cbb"]["status"] == "HOLD":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
