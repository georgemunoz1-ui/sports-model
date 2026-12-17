"""December 17 NHL hosted diagnostic preview. Never a native or registered card.

Run from the public sports-model checkout, with that checkout on PYTHONPATH.
Only sanitized receipts and verified, independently generated product streams
leave temporary acquisition storage. No provider quote or roster payloads.
"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil


DAY = "2026-12-17"
LEAGUE = "nhl"
FLAGS = dict(action_authority=False, registration_eligible=False,
             primary_eligible=False, qualification="NO_PICK")


def _reason(exc):
    # Never relay provider payloads, command output, paths or exception reprs.
    tokens = str(exc).split(":")
    safe = [s for s in tokens if s and s.isascii() and s.isupper()
            and s.replace("_", "").isalnum() and len(s) < 100]
    return ":".join(safe[:3]) or type(exc).__name__


def _unique(items):
    result = {}
    for item in items:
        if item["event_id"] in result:
            raise ValueError("DUPLICATE_NHL_EVENT")
        result[item["event_id"]] = item
    return result


def _build(work, output, report):
    from scripts import availability_fallback_preview as preview
    from scripts import daily_card_workflow as daily
    from scripts.capture_availability_reports import preflight_holds
    from scripts.daily_fixture_coverage import fixture_disposition
    from scripts.availability_preview_gate import require_verified_source
    from models.current import availability, common

    if availability.ENROLLED_FITS[LEAGUE]:
        raise ValueError("PREVIEW_ENROLLMENT_SCOPE_CHANGED")
    daily.validate_date(DAY)
    current, history = work / "current", work / "history"
    packages, sources = work / "packages", work / "availability"
    captured = preview.capture_preview(LEAGUE, DAY, current)
    records = daily.read(current / "report.json")["sources"]
    cutoff = daily.now()
    inventory = [fixture_disposition(LEAGUE, rec, DAY, cutoff,
                                     root=current, sources=records)
                 for rec in captured.values()]
    fixtures = _unique(f for f in inventory if f)
    for fixture in sorted(fixtures.values(), key=lambda f: (f["start_time_utc"], f["event_id"])):
        report["rows"].append({**fixture, **FLAGS, "state": "UNAVAILABLE",
                               "reason": fixture["reason"] or "PENDING_SOURCE_CHECKS"})
    if not fixtures or all(f["reason"] for f in fixtures.values()):
        return
    import time
    from scripts.nhl_atomic_capture import access_denied
    report["history_attempts"]=[]
    for attempt in range(4):
        daily.run("capture_team_histories", "--league", "nhl", "--season-scope", daily.SCOPE,
                  "--output", history, *(["--resume"] if attempt else []), allowed=(0,2))
        capture=daily.read(history/"report.json")
        report["history_attempts"].append(capture["pending_requests"])
        if any(access_denied(r) for r in capture["sources"]):
            raise ValueError("SOURCE_ACCESS_DENIED")
        if not capture["pending_requests"]: break
        time.sleep(10)
    else:
        raise ValueError("HISTORY_INCOMPLETE")
    daily.verify_manifest(history)
    # The unmodified package builder performs its fixed-procedure research refit.
    daily.run("prepare_initial_baselines", "--league", LEAGUE, "--history", history,
              "--current", current, "--output", packages, "--season-scope", daily.SCOPE,
              "--fixture-date", DAY)
    daily.run("capture_availability_reports", "--package", packages / LEAGUE / "package.json",
              "--date", DAY, "--output", sources, allowed=(0, 1))
    bundle = daily.read(sources / "bundle.json")
    with preview.package_environment(packages):
        package = common.load(LEAGUE)
        pkg, package_hash = package
        events = _unique(e for e in pkg["events"] if e["slate_date"] == DAY)
        holds = _unique(preflight_holds(bundle, pkg["events"], DAY, LEAGUE,
                                        fit_enrolled=False))
        cutoff = daily.now()
        stamp = cutoff.isoformat()
        common.current(pkg, stamp)
        if DAY not in pkg["covered_dates"] or (events.keys() | holds.keys()) - fixtures.keys():
            raise ValueError("NHL_PREVIEW_CENSUS")
        report.update(input_cutoff_utc=stamp, package_sha256=package_hash,
                      model_state_sha256=pkg["model_sha256"],
                      preparation_code_sha256=pkg["model_lineage"]["preparation_code_sha256"],
                      source_receipts=pkg["source_fetches"],
                      availability_bundle_sha256=daily.digest(sources / "bundle.json"),
                      evaluation_utc=bundle["evaluated_utc"])
        for row in report["rows"]:
            eid = row["event_id"]
            event, hold = events.get(eid), holds.get(eid)
            if hold:
                row["primary_hold"] = hold["reason"]
                row["team_report_sha256"] = (hold.get("team_report") or {}).get("sha256")
            try:
                reason = preview.admission(fixtures[eid], event, hold, cutoff)
                if reason:
                    row["reason"] = reason
                    continue
                require_verified_source(LEAGUE, event, hold, cutoff, sources)
                start = daily.instant(row["start_time_utc"])
                if daily.now() >= start:
                    raise ValueError("POST_START")
                folder = work / "draws" / eid.replace(":", "_")
                winner, laws, failures = preview.numerical_preview(
                    LEAGUE, event, package, stamp, folder)
                issued = daily.now()
                if issued >= start:
                    raise ValueError("POST_START_DURING_INFERENCE")
                for rec in laws.values():
                    rec.pop("reference_ladder", None)
                if set(laws) - {"margin", "total"}:
                    raise ValueError("UNEXPECTED_NHL_PRODUCT")
                candidate = dict(row, state="AVAILABILITY_FALLBACK", reason=None,
                                 issued_utc=issued.isoformat(), input_cutoff_utc=stamp,
                                 winner=winner, laws=laws,
                                 law_failures={k: _reason(ValueError(v)) for k, v in failures.items()})
                preview.verify_numeric_row(candidate, work)
                row.update(candidate)
            except Exception as exc:
                row["reason"] = _reason(exc)

    # Export only verified files for admitted games. An interrupted generation
    # can leave partial files in the temporary source tree, never in this list.
    for row in report["rows"]:
        if row["state"] != "AVAILABILITY_FALLBACK":
            continue
        relative = Path("draws") / row["event_id"].replace(":", "_")
        dest = output / relative
        dest.mkdir(parents=True, exist_ok=False)
        names = ["winner_draws.npy"]
        for product in row["laws"]:
            names.extend([product + "_law.json", product + "_draws.npy"])
        for name in names:
            shutil.copyfile(work / relative / name, dest / name)
        daily.write(dest / "manifest.json", daily.manifest(dest))
        preview.verify_numeric_row(row, output)
    final = daily.now()
    for row in report["rows"]:
        if (row["state"] == "AVAILABILITY_FALLBACK"
                and final >= daily.instant(row["start_time_utc"])):
            shutil.rmtree(output / "draws" / row["event_id"].replace(":", "_"))
            for field in ("issued_utc", "input_cutoff_utc", "winner", "laws", "law_failures"):
                row.pop(field, None)
            row.update(state="UNAVAILABLE", reason="POST_START_BEFORE_PREVIEW_PUBLICATION")
    report["generated_at_utc"] = final.isoformat()


def run(outdir):
    """Return the preview summary and seal a fresh nhl/ directory under outdir."""
    if os.environ.get("GITHUB_ACTIONS") != "true" or not os.environ.get("RUNNER_TEMP"):
        raise RuntimeError("HOSTED_ONLY")
    from scripts import daily_card_workflow as daily
    temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    root = Path(outdir).resolve()
    if root == temp or temp not in root.parents:
        raise ValueError("RUNNER_TEMP_OUTPUT_REQUIRED")
    output = root / "nhl"
    output.mkdir(parents=True, exist_ok=False)
    report = dict(FLAGS, league="NHL", date=DAY, rows=[], status="HOLD",
                  started_utc=daily.now().isoformat(), market_input=False,
                  canonical_registration=False, registered_count=0, official_units=0,
                  mode="TEAM_HISTORY_RESEARCH_PREVIEW", source_bytes_exported=False,
                  limitations=["NO_PLAYER_AVAILABILITY_FEATURES", "STARTER_BACKUP_NOT_BOUND",
                               "NO_JOINT_SCORE_LAW", "REST_AND_OT_SO_QUALIFICATION_UNRESOLVED",
                               "PREVIOUS_UTC_DAY_EXCLUDED", "NO_PREDICTIVE_VALIDATION"])
    with TemporaryDirectory(prefix="nhl-input-", dir=temp) as scratch:
        try:
            _build(Path(scratch), output, report)
        except Exception as exc:
            # A stage failure must never yield a partial numerical export.
            if (output / "draws").exists():
                shutil.rmtree(output / "draws")
            report["failure"] = _reason(exc)
            for row in report["rows"]:
                for field in ("issued_utc", "input_cutoff_utc", "winner", "laws", "law_failures"):
                    row.pop(field, None)
                if row["state"] != "UNAVAILABLE" or row["reason"] == "PENDING_SOURCE_CHECKS":
                    row.update(state="UNAVAILABLE", reason=report["failure"])
    report.setdefault("generated_at_utc", daily.now().isoformat())
    rows = report["rows"]
    count = sum("winner" in row for row in rows)
    counts = {key: sum(key in row.get("laws", {}) for row in rows)
              for key in ("margin", "total")}
    report.update(observed_fixture_count=len(rows), diagnostic_count=count,
                  product_counts={"winner": count, **counts}, primary_forecast_count=0)
    if count:
        report["status"] = ("DIAGNOSTIC" if count == len(rows) == min(counts.values())
                            else "PARTIAL_DIAGNOSTIC")
    daily.write(output / "summary.json", report)
    daily.write(output / "stage_manifest.json", daily.manifest(output, "stage_manifest.json"))
    daily.verify_nhl_transport(output)
    return report
