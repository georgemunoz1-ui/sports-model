"""Compare archived November CFB cards with the captured Pacific-date Division I census."""

import argparse
import csv
from hashlib import sha256
import json
import gzip
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.cfb_slate_sources import clock, PACIFIC

ORIGINAL14 = "November-14-2026-Pregame.json"
ORIGINAL21 = "Sports-Card-2026-11-21.json"
RECOVERY14 = "November-14-Recovery-models.zip"
NATIVE28 = "Sports betting/daily-card-2026-11-28-46132853175-1.zip"


def audit(sources, season, fbs_schedule, recovery_schedule, output):
    import pandas as pd

    output.mkdir(exist_ok=True, parents=True)
    normalized = (
        gzip.decompress(season.read_bytes())
        if season.suffix == ".gz"
        else season.read_bytes()
    )
    history = json.loads(normalized)
    frame = pd.read_parquet(fbs_schedule)
    frame["pacific_day"] = (
        pd.to_datetime(frame.start_date, utc=True, format="mixed")
        .dt.tz_convert(PACIFIC)
        .dt.strftime("%Y-%m-%d")
    )
    if history["problems"]:
        raise ValueError("Incomplete retrospective source data")
    all_events = {r["id"]: r for r in history["events"]}
    manifest = {}

    def archive(name, member=None):
        path = sources / name
        content = path.read_bytes() if member is None else ZipFile(path).read(member)
        manifest[name + ("!" + member if member else "")] = sha256(content).hexdigest()
        return json.loads(content)

    first14 = archive(ORIGINAL14)
    assert first14["coverage"]["CFB"]["blocker"] == "CURRENT_MODEL_PACKAGE_MISSING"
    orig21 = archive(ORIGINAL21)
    rec21 = archive("November-21-Missing-Forecast-Recheck-Final.zip", "assessment.json")
    assert rec21["original_card_sha256"] == manifest[ORIGINAL21]
    rec14 = archive(RECOVERY14, "current-cfb/diagnostic_card.json")
    package14 = archive(RECOVERY14, "packages/cfb/package.json")
    attested = next(
        x
        for x in package14["source_fetches"]
        if x["source"].endswith("/cfb_schedules_2026.parquet")
    )
    if sha256(recovery_schedule.read_bytes()).hexdigest() != attested["sha256"]:
        raise ValueError("Wrong pregame November 14 source bytes")
    vintage = pd.read_parquet(recovery_schedule)
    original_starts = dict(
        zip(vintage.game_id.astype(str), vintage.start_date, strict=True)
    )
    native28 = archive(NATIVE28, "native/cfb/diagnostic_card.json")
    output_rows = []
    summary = {}
    off_date = []
    for day, first, card in [
        ("2026-11-14", first14["rows"], rec14),
        ("2026-11-21", orig21["fixtures"], None),
        ("2026-11-28", native28["forecasts"], native28),
    ]:
        first_ids = {
            r["event_id"].split(":")[-1]
            for r in first
            if r.get("league", "cfb").lower() == "cfb"
        }
        native = (
            {r["event_id"].split(":")[-1]: r for r in card["forecasts"]} if card else {}
        )
        slate = {
            k: e
            for k, e in all_events.items()
            if clock(e["kickoff"]).astimezone(PACIFIC).date().isoformat() == day
        }
        fbs_ids = set(frame.loc[frame.pacific_day == day, "game_id"].astype(str))
        if fbs_ids != {
            eid for eid, e in slate.items() if "FBS" in e["division"].split("/")
        }:
            raise ValueError(
                "Independent FBS event ID reconciliation failed for " + day
            )
        earliest = min(clock(e["kickoff"]) for e in slate.values())
        for eid in sorted((set(native) | first_ids) - set(slate)):
            off_date.append(
                dict(
                    card_date=day,
                    event_id=eid,
                    current_event=all_events.get(eid),
                    in_original_card=eid in first_ids,
                    forecast_kickoff=native.get(eid, {}).get("start_time_utc"),
                )
            )
        rows = []
        for eid, e in sorted(
            slate.items(), key=lambda pair: (pair[1]["kickoff"], pair[0])
        ):
            r = native.get(eid)
            issued = clock(card["generated_at_utc"]) if r else None
            start = clock(e["kickoff"])
            on_time = bool(r and issued < start and issued < clock(r["start_time_utc"]))
            source_start = original_starts.get(eid) if day == "2026-11-14" else None
            if r:
                reason = "RETAINED_NATIVE_SIMULATION"
            elif e["division"] != "FBS/FBS":
                reason = "OUTSIDE_FBS_VS_FBS_NATIVE_PACKAGE"
            elif day == "2026-11-21":
                reason = (
                    "MISSING_MODEL_PACKAGE"
                    if eid in first_ids
                    else "ABSENT_FROM_ORIGINAL_BOARD"
                )
            elif day == "2026-11-14" and start <= clock(rec14["generated_at_utc"]):
                reason = "KICKOFF_PASSED_BY_RECOVERY"
            elif (
                source_start
                and clock(source_start) <= clock(package14["captured_at_utc"]) < start
            ):
                reason = "STALE_SOURCE_KICKOFF_EXCLUDED_BEFORE_ACTUAL_START"
            else:
                reason = "ABSENT_FROM_RECOVERED_PACKAGE_CAUSE_UNRESOLVED"
            rows.append(
                dict(
                    date=day,
                    event_id=eid,
                    away=e["away_name"],
                    home=e["home_name"],
                    division=e["division"],
                    kickoff_pt=start.astimezone(PACIFIC).isoformat(),
                    original_card_listed=eid in first_ids,
                    original_card_disposition=(
                        "NATIVE_SIMULATION"
                        if day == "2026-11-28"
                        else "MISSING_MODEL_PACKAGE"
                    )
                    if eid in first_ids
                    else "NOT_LISTED",
                    archive_disposition=reason,
                    native_forecast_found=bool(r),
                    recovery_source_start_utc=source_start or "",
                    original_issued_utc=issued.isoformat() if issued else "",
                    original_kickoff_utc=r["start_time_utc"] if r else "",
                    before_own_kickoff=on_time,
                    before_first_kickoff=bool(on_time and issued < earliest),
                    kickoff_matches_archive=(clock(r["start_time_utc"]) == start)
                    if r
                    else "",
                    draws=r["simulation"]["binary"]["count"] if r else "",
                    draws_sha256=r["simulation"]["binary"]["sha256"] if r else "",
                    model_id=r["model_id"] if r else "",
                )
            )
        summary[day] = dict(
            scheduled=len(rows),
            corroborated_fbs_participant_ids=len(fbs_ids),
            original_listed=sum(x["original_card_listed"] for x in rows),
            archived_native_card_rows=len(native),
            retained_before_own=sum(x["before_own_kickoff"] for x in rows),
            before_first_kickoff=sum(x["before_first_kickoff"] for x in rows),
            no_native_forecast_found=sum(not x["native_forecast_found"] for x in rows),
            retained_with_revised_kickoff=sum(
                x["kickoff_matches_archive"] is False for x in rows
            ),
        )
        output_rows.extend(rows)
    with (output / "games.csv").open("w", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=list(output_rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(output_rows)
    manifest["normalized-season.json"] = sha256(normalized).hexdigest()
    manifest["November-14-cfbfastR-parquet"] = attested["sha256"]
    manifest[fbs_schedule.name] = sha256(fbs_schedule.read_bytes()).hexdigest()
    (output / "summary.json").write_text(
        json.dumps(
            dict(summary=summary, archived_off_date=off_date, sources_sha256=manifest),
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archives", type=Path, required=True)
    p.add_argument("--season", type=Path, required=True)
    p.add_argument("--fbs-schedule", type=Path, required=True)
    p.add_argument("--recovery-schedule", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    audit(a.archives, a.season, a.fbs_schedule, a.recovery_schedule, a.output)
