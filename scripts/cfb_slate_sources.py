"""Division I membership and team schedules, independent of ranked scoreboard windows."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from datetime import datetime

PACIFIC = ZoneInfo("America/Los_Angeles")
SITE = "https://site.api.espn.com/apis/site/v2/sports/football/college-football"
STANDINGS = (
    "https://site.api.espn.com/apis/v2/sports/football/college-football/standings"
)


def clock(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Kickoff must include timezone")
    return parsed


def members(tree, group):
    if str(tree["id"]) != str(group):
        raise ValueError("Wrong standings subdivision")
    ids = set()

    def visit(node):
        for entry in node.get("standings", {}).get("entries", []):
            ids.add(str(entry["team"]["id"]))
        for child in node.get("children", []):
            visit(child)

    visit(tree)
    if not ids:
        raise ValueError("Empty subdivision membership")
    return ids


def fetch(task):
    label, url, root = task
    for _ in range(3):
        try:
            with urlopen(
                Request(url, headers={"User-Agent": "sports-model/research"}),
                timeout=20,
            ) as response:
                raw = response.read()
            parsed = json.loads(raw)
            (root / (label + ".json")).write_bytes(raw)
            return (
                label,
                parsed,
                dict(
                    captured_utc=datetime.now(ZoneInfo("UTC")).isoformat(),
                    url=url,
                    sha256=hashlib.sha256(raw).hexdigest(),
                ),
            )
        except (OSError, ValueError) as exc:
            reason = str(exc)
    return label, None, dict(url=url, error=reason)


def fixture(event):
    comp = event["competitions"][0]
    if str(comp["id"]) != str(event["id"]):
        raise ValueError("Conflicting event IDs")
    sides = {t["homeAway"]: t for t in comp["competitors"]}
    status = comp["status"]["type"]
    row = dict(
        id=str(event["id"]),
        kickoff=clock(event["date"]).isoformat(),
        neutral=bool(comp.get("neutralSite")),
        status=status["name"],
        timed=comp.get("timeValid", True)
        and event.get("timeValid", True)
        and event.get("dateValid", True),
        final=bool(status.get("completed")),
    )
    for side in ("home", "away"):
        t = sides[side]
        row[side] = str(t["team"]["id"])
        row[side + "_name"] = t["team"]["displayName"]
        row[side + "_aliases"] = sorted(
            {
                t["team"][k]
                for k in ("location", "displayName", "shortDisplayName")
                if t["team"].get(k)
            }
        )
        if row["final"] and status["name"] == "STATUS_FINAL":
            score = t.get("score")
            score = score.get("value") if isinstance(score, dict) else score
            if score is not None:
                row[side + "_score"] = int(score)
    return row


def collect(day, root):
    """Keep missing team feeds and conflicting identities visible to the caller."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    season = day.year - int(day.month < 3)
    membership, receipts, problems, events = {}, {}, [], {}
    for group, level in [(80, "FBS"), (81, "FCS")]:
        label, body, rec = fetch(
            (
                f"group-{group}",
                f"{STANDINGS}?season={season}&level=3&group={group}",
                root,
            )
        )
        receipts[label] = rec
        if body is None or body.get("season", {}).get("year") != season:
            problems.append(label)
            continue
        try:
            roster = members(body, group)
        except (ValueError, KeyError, TypeError) as exc:
            problems.append(f"{label}: {exc}")
            continue
        for tid in roster:
            if tid in membership:
                problems.append("Conflicting subdivision for team " + tid)
                continue
            membership[tid] = level
    tasks = [
        (
            f"{tid}-{phase}",
            f"{SITE}/teams/{tid}/schedule?season={season}&seasontype={phase}",
            root,
        )
        for tid in sorted(membership)
        for phase in (2, 3)
    ]
    conflicts = set()
    with ThreadPoolExecutor(max_workers=12) as pool:
        for label, body, rec in pool.map(fetch, tasks):
            receipts[label] = rec
            tid = label.split("-")[0]
            if (
                body is None
                or body.get("season", {}).get("year") != season
                or str(body.get("team", {}).get("id")) != tid
                or not isinstance(body.get("events"), list)
            ):
                problems.append(label)
                continue
            for e in body["events"]:
                if e["season"]["year"] != season:
                    continue
                try:
                    row = fixture(e)
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    problems.append(f"{label}/{e.get('id', 'unknown')}: {exc}")
                    continue
                if tid not in {row["home"], row["away"]}:
                    problems.append(label + " unrelated event " + row["id"])
                    continue
                eid = row["id"]
                old = events.get(eid)
                if old and any(
                    old.get(k) != row.get(k)
                    for k in (
                        "home",
                        "away",
                        "kickoff",
                        "neutral",
                        "home_score",
                        "away_score",
                    )
                ):
                    conflicts.add(eid)
                events[eid] = row
    for eid, r in events.items():
        r["division"] = "/".join(
            membership.get(r[k], "OTHER") for k in ("away", "home")
        )
        r["conflict"] = eid in conflicts
    (root / "manifest.json").write_text(json.dumps(receipts, sort_keys=True))
    return list(events.values()), problems


def audit_day(day, output):
    """Keep the independent FCS/FBS census separate from any model result."""
    rows, errors = collect(day, output / "sources")
    on_day = [r for r in rows if clock(r["kickoff"]).astimezone(PACIFIC).date() == day]
    if any(r["conflict"] or not r["timed"] for r in on_day):
        errors.append("AMBIGUOUS_EVENT")
    manifest = json.loads((output / "sources/manifest.json").read_bytes())
    for label, item in manifest.items():
        if "sha256" in item and hashlib.sha256((output / "sources" / (label+".json")).read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("CFB_MEMBER_HASH")
    result = {"date": str(day), "scope": "ESPN_FBS_FCS_MEMBER_SCHEDULES",
              "fixtures": on_day, "source_errors": errors, "sources": len(manifest),
              "status": "SCHEDULE_UNKNOWN" if errors else ("GAMES_PRESENT" if on_day else "NO_GAMES_VERIFIED"),
              "action_authority": False}
    (output / "census.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return result


if __name__ == "__main__":
    import argparse
    from datetime import date
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.date != datetime.now(PACIFIC).date():
        parser.error("CURRENT_PACIFIC_DATE_REQUIRED")
    raise SystemExit(2 if audit_day(args.date, args.output)["source_errors"] else 0)
