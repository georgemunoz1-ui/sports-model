"""Full dated CFB census, first-issue research forecasts, and immutable refresh."""

import argparse
import base64
import datetime as dt
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import daily_card_workflow as daily
from scripts.cfb_slate_sources import clock, collect, PACIFIC
from scripts.cfb_score_simulation import fit_scores, digest

COUNT = 100_000
SCHEMA = "sports.cfb.full_slate.v1"


def utc():
    return dt.datetime.now(dt.timezone.utc)


def pack(array):
    a = np.ascontiguousarray(array)
    return dict(
        shape=list(a.shape),
        dtype=a.dtype.str,
        sha256=hashlib.sha256(a.tobytes()).hexdigest(),
        bytes=base64.b64encode(zlib.compress(a.tobytes())).decode(),
    )


def unpack(record):
    data = zlib.decompress(base64.b64decode(record["bytes"], validate=True))
    if hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise ValueError("Original simulation hash mismatch")
    if (record["dtype"], tuple(record["shape"])) not in {
        ("|u1", (COUNT,)),
        ("<i2", (COUNT, 2)),
    }:
        raise ValueError("Unexpected simulation domain")
    return np.frombuffer(data, dtype=record["dtype"]).reshape(record["shape"])


def validate_record(f):
    if digest(f["payload"]) != f["sha256"]:
        raise ValueError("Original forecast hash mismatch")
    r = f["payload"]
    if (
        not clock(r["issued"]) < clock(r["kickoff"])
        or r["action_authority"] is not False
    ):
        raise ValueError("Invalid original pregame issuance")
    arr = unpack(r["draws"])
    if (
        not 0 <= r["home_win"] <= 1
        or (arr.ndim == 1 and not np.isin(arr, [0, 1]).all())
        or (arr.ndim == 2 and (np.any(arr < 0) or np.any(arr[:, 0] == arr[:, 1])))
    ):
        raise ValueError("Invalid football winner or score domain")
    empirical = float(arr.mean() if arr.ndim == 1 else np.mean(arr[:, 0] > arr[:, 1]))
    if not np.isclose(empirical, r["sim_home_win"], rtol=0, atol=1e-12):
        raise ValueError("Original distribution mismatch")


def prior_records(path, day, censuses=None):
    """Overlapping prior runs must agree on the same frozen event bytes."""
    records = {}
    if not path:
        return records
    if not Path(path).is_dir():
        raise ValueError("Missing prior forecast directory")
    for file in sorted(Path(path).rglob("snapshot.json.gz")):
        with gzip.open(file, "rt") as fp:
            snapshot = json.load(fp)
        if snapshot["schema"] != SCHEMA or snapshot["date"] != day.isoformat():
            raise ValueError("Wrong prior slate")
        if censuses is not None:
            for signature, timestamp in snapshot.get("censuses", {}).items():
                if clock(timestamp) > clock(snapshot["created"]):
                    raise ValueError("Census timestamp exceeds archive clock")
                if signature not in censuses or clock(timestamp) < clock(
                    censuses[signature]
                ):
                    censuses[signature] = timestamp
        for eid, r in snapshot["originals"].items():
            validate_record(r)
            if r["payload"]["id"] != eid or (eid in records and r != records[eid]):
                raise ValueError("Conflicting original forecast: " + eid)
            records[eid] = r
    return records


def native_records(card, day):
    if card is None or not card.is_file():
        return {}
    proof = daily.verify_draws(card, day.isoformat(), "cfb")
    allowed = set(proof["verified_event_ids"])
    data = daily.read(card)
    out = {}
    reviews = {}
    path = card.with_name("forecast_review.json")
    if path.is_file():
        review = daily.read(path)
        if review["parent_card_sha256"] != digest(data):
            raise ValueError("Original forecast review parent mismatch")
        reviews = {item["event_id"]: item for item in review["rows"]}
    for r in data["forecasts"]:
        if r["event_id"] not in allowed:
            continue
        eid = r["event_id"].split(":")[1]
        draw_path = (
            card.parent
            / "draws"
            / Path(r["simulation"]["draw_directory"]).name
            / "winner_draws.npy"
        )
        binary = r["simulation"]["binary"]
        # Native winner draws encode the home outcome regardless of the model pick.
        arr = np.load(draw_path, allow_pickle=False).astype("uint8")
        if not np.isin(arr, [0, 1]).all() or not np.isclose(
            arr.mean(), binary["home_win_probability"]
        ):
            raise ValueError("Native draw orientation mismatch")
        out[eid] = (r, data["generated_at_utc"], arr, reviews.get(r["event_id"]))
    return out


def census_signature(rows):
    return digest(
        sorted(
            (
                r["id"],
                clock(r["kickoff"]).isoformat(),
                r["division"],
                r["identity"],
                r["disposition"] in {"STATUS_CANCELED", "STATUS_POSTPONED"},
            )
            for r in rows
        )
    )


def build(
    day,
    events,
    issues,
    originals,
    native,
    simulate,
    source_hash,
    now=utc,
    censuses=None,
):
    originals = dict(originals)
    slate = {
        r["id"]: r
        for r in events
        if clock(r["kickoff"]).astimezone(PACIFIC).date() == day
    }
    rows = []
    for eid, e in sorted(slate.items(), key=lambda item: (item[1]["kickoff"], item[0])):
        reason = None
        identity = [e["home"], e["away"], e["neutral"]]
        if eid in originals:
            old = originals[eid]["payload"]
            if (
                old["identity"] != identity
                or clock(old["kickoff"]) != clock(e["kickoff"])
                or e["conflict"]
                or not e["timed"]
            ):
                reason = "SCHEDULE_CHANGED_OR_CONFLICT"
            elif e["status"] in {"STATUS_CANCELED", "STATUS_POSTPONED"}:
                reason = e["status"]
        elif e["conflict"] or not e["timed"]:
            reason = "SCHEDULE_CONFLICT_OR_TIME_TBD"
        elif e["status"] in {"STATUS_CANCELED", "STATUS_POSTPONED"}:
            reason = e["status"]
        else:
            try:
                if eid in native:
                    r, issued, arr, review = native[eid]
                    if clock(r["start_time_utc"]) != clock(e["kickoff"]):
                        raise ValueError("NATIVE_KICKOFF_MISMATCH")
                    # The packaged event identity is checked at ingestion, below.
                    nmodel = r["model_id"]
                    ph = (
                        r["model_p"]
                        if r["model_winner"] == r["home_team"]
                        else 1 - r["model_p"]
                    )
                    details = dict(
                        model=nmodel,
                        home_win=ph,
                        state_sha256=r["model_state_config_hash"],
                        input_sha256=r["input_snapshot_hash"],
                        seed=r["simulation"]["binary"]["seed"],
                        native_winner=r["model_winner"],
                        frozen_review=review,
                        projected_total=r.get("projected_total"),
                        projected_winner_margin=r.get("projected_margin"),
                        native_card_row_sha256=digest(r),
                    )
                    sim_home = float(arr.mean())
                else:
                    if (
                        clock(e["kickoff"]) <= now()
                        or e["status"] != "STATUS_SCHEDULED"
                    ):
                        raise ValueError("POST_START_NO_PREGAME_RECEIPT")
                    if simulate is None:
                        raise ValueError("SCORE_MODEL_INPUTS_UNAVAILABLE")
                    arr, details = simulate(e, COUNT)
                    issued = now().isoformat()
                    sim_home = float(np.mean(arr[:, 0] > arr[:, 1]))
                payload = dict(
                    **details,
                    id=eid,
                    identity=identity,
                    home_name=e["home_name"],
                    away_name=e["away_name"],
                    kickoff=e["kickoff"],
                    division=e["division"],
                    issued=issued,
                    sim_home_win=sim_home,
                    source_manifest_sha256=source_hash,
                    code_sha256=daily.digest(
                        Path(__file__)
                        if eid in native
                        else ROOT / "scripts/cfb_score_simulation.py"
                    ),
                    draws=pack(arr),
                    action_authority=False,
                )
                if clock(issued) >= clock(e["kickoff"]):
                    raise ValueError("COMPLETED_AFTER_KICKOFF")
                original = dict(payload=payload, sha256=digest(payload))
                validate_record(original)
                originals[eid] = original
            except ValueError as error:
                reason = str(error)
        rows.append(
            dict(
                id=eid,
                kickoff=e["kickoff"],
                home=e["home_name"],
                away=e["away_name"],
                division=e["division"],
                identity=identity,
                disposition=reason or "PREGAME_SIMULATED",
                original_sha256=originals[eid]["sha256"] if eid in originals else None,
            )
        )
    for eid in sorted(set(originals) - set(slate)):
        old = originals[eid]["payload"]
        rows.append(
            dict(
                id=eid,
                kickoff=old["kickoff"],
                home=old["home_name"],
                away=old["away_name"],
                division=old["division"],
                identity=old["identity"],
                disposition="MISSING_FROM_REFRESH_SCHEDULE",
                original_sha256=originals[eid]["sha256"],
            )
        )
    missing = set(originals) - set(slate)
    issues = list(issues) + [
        "PRIOR_EVENT_MISSING_FROM_CURRENT_SCHEDULE:" + eid for eid in sorted(missing)
    ]
    active = [
        r
        for r in rows
        if r["disposition"] not in {"STATUS_CANCELED", "STATUS_POSTPONED"}
    ]
    earliest = min((clock(r["kickoff"]) for r in active), default=None)
    ready = [r for r in active if r["disposition"] == "PREGAME_SIMULATED"]
    timely = sum(
        clock(originals[r["id"]]["payload"]["issued"]) < earliest for r in ready
    )
    captured = now()
    censuses = dict(censuses or {})
    signature = census_signature(rows)
    if not issues and signature not in censuses:
        censuses[signature] = captured.isoformat()
    timely_census = signature in censuses and (
        earliest is None or clock(censuses[signature]) < earliest
    )
    return dict(
        schema=SCHEMA,
        date=day.isoformat(),
        created=captured.isoformat(),
        censuses=censuses,
        counted_before_first=timely_census,
        earliest_kickoff=earliest.isoformat() if earliest else None,
        scheduled=len(rows),
        active=len(active),
        simulated=len(ready),
        before_first_kickoff=timely,
        complete=not issues and timely_census and len(active) == timely,
        issues=issues,
        rows=rows,
        originals=originals,
        action_authority=False,
        official_units=0,
    )


def read_board(root, day, run_id, attempt, output=None):
    with gzip.open(root / "snapshot.json.gz", "rt") as stream:
        snap = json.load(stream)
    coverage = daily.read(root / "coverage.json")
    if (
        snap["schema"] != SCHEMA
        or snap["date"] != day
        or snap["run_id"] != run_id
        or snap["attempt"] != attempt
        or snap["action_authority"] is not False
        or snap["official_units"] != 0
        or coverage != {k: v for k, v in snap.items() if k != "originals"}
    ):
        raise ValueError("Full CFB artifact identity or coverage mismatch")
    rows = snap["rows"]
    ids = [r["id"] for r in rows]
    if (
        len(set(ids)) != len(ids)
        or len(ids) != snap["scheduled"]
        or set(snap["originals"]) - set(ids)
    ):
        raise ValueError("Full CFB event count mismatch")
    excluded = {"STATUS_CANCELED", "STATUS_POSTPONED"}
    earliest = min(
        (clock(r["kickoff"]) for r in rows if r["disposition"] not in excluded),
        default=None,
    )
    before_first = simulated = 0
    board = []
    reviews = {}
    for row in rows:
        record = snap["originals"].get(row["id"])
        valid = row["disposition"] == "PREGAME_SIMULATED"
        if valid and not record:
            raise ValueError("Missing frozen CFB record")
        payload = {}
        if record:
            validate_record(record)
            payload = record["payload"]
            if (
                row["original_sha256"] != record["sha256"]
                or payload["id"] != row["id"]
                or (valid and clock(payload["kickoff"]) != clock(row["kickoff"]))
            ):
                raise ValueError("CFB original/event mismatch")
        home = payload.get("home_win", 0.5) >= 0.5
        sim = payload.get("sim_home_win")
        if valid:
            before_first += clock(payload["issued"]) < earliest
            simulated += 1
        review = payload.get("frozen_review") if valid else None
        if review:
            reviews[row["id"]] = dict(original_sha256=record["sha256"], review=review)
        mean = payload.get("mean_score")
        board.append(
            dict(
                league="cfb",
                event_id="CFB:" + row["id"],
                away=row["away"],
                home=row["home"],
                start_utc=row["kickoff"],
                native_status=row["disposition"],
                verified_pregame=valid,
                model_id=payload.get("model"),
                winner=(row["home"] if home else row["away"]) if valid else None,
                winner_probability=(
                    payload["home_win"] if home else 1 - payload["home_win"]
                )
                if valid
                else None,
                simulated_winner_probability=(sim if home else 1 - sim)
                if valid
                else None,
                projected_total=(sum(mean) if mean else payload.get("projected_total"))
                if valid
                else None,
                projected_winner_margin=(
                    (mean[0] - mean[1]) * (1 if home else -1)
                    if mean
                    else payload.get("projected_winner_margin")
                )
                if valid
                else None,
                market_status="NO_AUTHENTIC_EXACT_LINE_COMPARISON",
                qualification="NO_PICK",
                available_distributions=(
                    ", ".join(sorted(review["products"]))
                    if review
                    else ("paired scores" if mean else "winner")
                )
                if valid
                else "",
                forecast_review="cfb_original_reviews.json"
                if review and output
                else None,
                exact_contracts=json.dumps(
                    review["contracts"] if review else [], separators=(",", ":")
                ),
            )
        )
    signature = census_signature(rows)
    first_census = snap["censuses"].get(signature)
    counted = first_census is not None and (
        earliest is None or clock(first_census) < earliest
    )
    active = sum(row["disposition"] not in excluded for row in rows)
    if (
        before_first != snap["before_first_kickoff"]
        or simulated != snap["simulated"]
        or active != snap["active"]
        or counted != snap["counted_before_first"]
        or snap["complete"]
        != (counted and not snap["issues"] and active == before_first)
    ):
        raise ValueError("CFB kickoff coverage mismatch")
    if output and reviews:
        daily.write(output / "cfb_original_reviews.json", reviews)
    return board, coverage


def make_native(day, root):
    from concurrent.futures import ThreadPoolExecutor
    from scripts.capture_model_recovery import binary, cfb_sources

    recovery = root / "inputs" / "recovery"
    recovery.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        receipts = list(
            pool.map(
                lambda spec: binary(recovery, spec),
                cfb_sources(day.year - int(day.month < 3)),
            )
        )
    if any(r["status"] != "CAPTURED" for r in receipts):
        raise ValueError("FBS_SOURCE_ACQUISITION_FAILED")
    daily.write(
        recovery / "report.json",
        dict(
            created_at_utc=utc().isoformat(),
            source_capture_only=True,
            sources=[],
            binary_sources=receipts,
            action_authority=False,
        ),
    )
    daily.write(recovery / "manifest.json", daily.manifest(recovery))
    daily.shared("cfb", day.isoformat(), recovery.parent, root / "native")
    return root / "native/card/diagnostic_card.json"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--date", required=True, type=dt.date.fromisoformat)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--previous", type=Path)
    p.add_argument("--native", type=Path)
    p.add_argument(
        "--native-history",
        type=Path,
        help="Verified native card artifacts from earlier dated runs",
    )
    args = p.parse_args()
    day = args.date
    today = utc().astimezone(PACIFIC).date()
    if day not in {today, today + dt.timedelta(days=1)}:
        p.error("Only current or next Pacific slate can be issued")
    args.output.mkdir(parents=True, exist_ok=False)
    events, issues = collect(day, args.output / "season")
    censuses = {}
    originals = prior_records(args.previous, day, censuses)
    native = {}
    candidates = (
        list(args.native_history.glob("*/card/diagnostic_card.json"))
        if args.native_history
        else []
    )
    if args.native and args.native not in candidates:
        candidates.append(args.native)

    def ingest(card):
        verified = native_records(card, day)
        package = daily.read(card.parents[1] / "packages/cfb/package.json")
        roster = {r["event_id"].split(":")[-1]: r for r in package["events"]}
        for e in events:
            eid = e["id"]
            if eid not in verified:
                continue
            v = roster[eid]
            if v.get("home_id") is not None and v.get("away_id") is not None:
                matched = [str(v["home_id"]), str(v["away_id"])] == [
                    e["home"],
                    e["away"],
                ]
            else:
                # Legacy packages carry school names. Only accept exact source aliases.
                matched = v["home_team"] in e.get("home_aliases", []) and v[
                    "away_team"
                ] in e.get("away_aliases", [])
            if (
                not matched
                or v["neutral_site"] != e["neutral"]
                or clock(v["start_time_utc"]) != clock(e["kickoff"])
            ):
                issues.append("NATIVE_SCHEDULE_MISMATCH:" + eid)
                continue
            if eid not in native or clock(verified[eid][1]) < clock(native[eid][1]):
                native[eid] = verified[eid]

    for card in candidates:
        ingest(card)
    needs_native = any(
        r["division"] == "FBS/FBS"
        and r["id"] not in originals
        and r["id"] not in native
        and clock(r["kickoff"]).astimezone(PACIFIC).date() == day
        and clock(r["kickoff"]) > utc()
        for r in events
    )
    if needs_native:
        try:
            ingest(make_native(day, args.output))
        except (
            ValueError,
            OSError,
            RuntimeError,
            subprocess.CalledProcessError,
        ) as err:
            issues.append("NATIVE_FBS_UNAVAILABLE:" + str(err))
    source_hashes = [daily.digest(args.output / "season/manifest.json")]
    simulate = None
    pending = [
        r
        for r in events
        if clock(r["kickoff"]).astimezone(PACIFIC).date() == day
        and r["id"] not in originals
        and r["id"] not in native
        and clock(r["kickoff"]) > utc()
    ]
    if pending:
        try:
            # Early-season fits need previous-season team history and held-out errors.
            history = events
            if day.month in {7, 8, 9, 10}:
                previous, errors = collect(
                    dt.date(day.year - 1, 11, 1), args.output / "previous-season"
                )
                issues.extend(errors)
                source_hashes.append(
                    daily.digest(args.output / "previous-season/manifest.json")
                )
                history = previous + events
            simulate = fit_scores(history, day, utc())
        except ValueError as err:
            issues.append(str(err))
    snapshot = build(
        day,
        events,
        issues,
        originals,
        native,
        simulate,
        digest(source_hashes),
        censuses=censuses,
    )
    snapshot["run_id"] = os.getenv("GITHUB_RUN_ID")
    snapshot["attempt"] = os.getenv("GITHUB_RUN_ATTEMPT")
    temporary = args.output / "snapshot.tmp"
    with gzip.open(temporary, "wt") as handle:
        json.dump(snapshot, handle, separators=(",", ":"), allow_nan=False)
    summary = {k: v for k, v in snapshot.items() if k != "originals"}
    daily.write(args.output / "coverage.json", summary)
    temporary.replace(args.output / "snapshot.json.gz")
    print(json.dumps({k: v for k, v in summary.items() if k not in {"rows", "issues"}}))
    return 0 if snapshot["complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
