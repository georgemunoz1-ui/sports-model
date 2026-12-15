"""Bind the public research card to its producer, dated inputs and original numeric identities."""
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import re
import subprocess

from scripts.card_admission import AdmissionError, bound_file, require, stamp


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def runtime_identity():
    versions = {"python": platform.python_version()}
    for name in ("numpy", "scipy", "pandas"):
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def code_changes(root):
    scopes = ("scripts", "models", "pipelines", ".github")
    diff = subprocess.check_output(["git", "diff", "--no-ext-diff", "--binary", "HEAD", "--", *scopes], cwd=root)
    names = subprocess.check_output(["git", "ls-files", "-z", "--others", "--exclude-standard", "--", *scopes],
                                    cwd=root)
    if not diff and not names:
        return None
    entries = {os.fsdecode(raw): sha256((root / os.fsdecode(raw)).read_bytes()).hexdigest()
               for raw in names.split(b"\0") if raw}
    return fingerprint({"tracked": sha256(diff).hexdigest(), "untracked": entries})


def execution():
    root = Path(__file__).resolve().parents[1]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True,
                                     cwd=root).strip()
    hosted = os.environ.get("GITHUB_ACTIONS") == "true"
    changes = code_changes(root)
    if hosted:
        require(changes is None, "HOSTED_CODE_DIFFERS_FROM_COMMIT")
        require(commit == os.environ.get("GITHUB_SHA") and bool(os.environ.get("GITHUB_RUN_ID")),
                "HOSTED_PRODUCER_IDENTITY")
    return {"commit": commit, "code_changes_sha256": changes, "run_id": os.getenv("GITHUB_RUN_ID"), "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
            "execution": "github_actions" if hosted else "local", "trigger": os.getenv("GITHUB_EVENT_NAME"),
            "runtime": runtime_identity()}


def check_producer(producer):
    require(re.fullmatch("[0-9a-f]{40}", producer.get("commit") or "") and
            producer.get("execution") in {"local", "github_actions"} and
            isinstance(producer.get("runtime"), dict) and producer["runtime"].get("python"),
            "PROVENANCE_PRODUCER")
    if producer["execution"] == "github_actions":
        require(producer.get("run_id") and producer.get("run_attempt"), "PROVENANCE_HOSTED_RUN")


def assembler_for_readback(saved):
    require(isinstance(saved, dict) and isinstance(saved.get("assembler"), dict), "PUBLICATION_ASSEMBLER_MISSING")
    producer = saved["assembler"]
    check_producer(producer)
    if os.getenv("GITHUB_ACTIONS") == "true":
        require(producer == execution(), "HOSTED_ASSEMBLER_MISMATCH")
    return producer


def source(url, retrieved, digest, cutoff, observed=None, *, retained_kind=None):
    require(isinstance(url, str) and (retained_kind or url.startswith(("http://", "https://"))), "PROVENANCE_SOURCE_URL")
    require(re.fullmatch("[a-f0-9]{64}", digest or ""), "PROVENANCE_SOURCE_DIGEST")
    require(stamp(retrieved) <= stamp(cutoff), "PROVENANCE_SOURCE_AFTER_CUTOFF")
    if observed is not None:
        require(stamp(observed) <= stamp(retrieved), "PROVENANCE_SOURCE_CLOCK_ORDER")
    record = {"source": url, "retrieved_utc": retrieved, "observed_utc": observed, "sha256": digest}
    if retained_kind:
        record["reference_kind"] = retained_kind
    return record


def fetch_source(entry, cutoff, league):
    # Two selected seasonal producers declare a content-addressed input alongside their URLs.
    # Keep the exact producer label and byte identity; neither is a provider observation.
    kind = {("wnba", "retained current ESPN raw evidence"): "operational_capture_manifest",
            ("mlb", "retained staged MLB results"): "staged_result_bytes"}.get((league, entry["source"]))
    return source(entry["source"], entry["fetched_at_utc"], entry["sha256"], cutoff, retained_kind=kind)


def cbb_sources(stage_root, card):
    """The pinned CBB producer binds the model inputs and schedule to two separate manifests."""
    from scripts.daily_card_workflow import inside
    sources = []
    for subdir, key, entries in (("inputs", "input_manifest_sha256", "entries"),
                                 ("reconciliation", "reconciliation_manifest_sha256", "sources")):
        raw = bound_file(stage_root, {"path": subdir + "/manifest.json", "sha256": card[key]})
        for entry in json.loads(raw)[entries]:
            with inside(stage_root / subdir, entry["file"]).open("rb") as stream:
                require(file_digest(stream, "sha256").hexdigest() == entry["sha256"], "CBB_PROVENANCE_SOURCE_BYTES")
            sources.append(source(entry["url"], entry["retrieved_at_utc"], entry["sha256"], card["as_of_utc"]))
    return sources


def fixture(card, row, root, runtime, shared_sources=()):
    cutoff, issued = card["as_of_utc"], card["generated_at_utc"]
    require(stamp(cutoff) <= stamp(issued) < stamp(row["start_time_utc"]), "PROVENANCE_ISSUANCE_CLOCK")
    model, inputs, fitted = (row[k] for k in ("model_id", "input_snapshot_hash", "model_state_config_hash"))
    require(isinstance(model, str) and model and all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h)
                                                   for h in (inputs, fitted)), "PROVENANCE_MODEL_BINDING")
    league = card["league"].lower()
    snapshot = row.get("model_input_snapshot")
    if snapshot is not None:
        actual_hash = fingerprint(snapshot)
        if (league == "mlb" and model == "mlb.v13_and_d_logistic_2f.research.v1" and
                "package_sha256" not in snapshot and snapshot.get("model_id") == model):
            # The staged V13 adapter uses Python's default JSON separators for its signed input.
            actual_hash = sha256(json.dumps(snapshot, sort_keys=True, allow_nan=False).encode()).hexdigest()
        require(actual_hash == inputs, "PROVENANCE_INPUT_VECTOR_HASH")
    sim = row["simulation"]
    rng = sim.get("binary") or sim
    require(isinstance(rng.get("seed"), int), "PROVENANCE_RNG_SEED")
    require(runtime.get("python") and runtime.get("numpy"), "PROVENANCE_RUNTIME")
    season = row.get("season", card.get("season"))
    sources = list(shared_sources)
    for entry in (row.get("provenance") or {}).get("source_fetches", []):
        sources.append(fetch_source(entry, cutoff, league))
    trace = row.get("availability_execution") or {}
    observations = trace.get("observations", [])
    if observations:
        packet = trace["packet"]
        capture = json.loads(bound_file(root, packet["team_report"]))
        for obs in observations:
            sources.append(source(capture["url"], obs["retrieved"], obs["source_sha256"], cutoff, obs["observed"]))
        if "parent_package" in packet:
            parent = json.loads(bound_file(root, packet["parent_package"]))
        else:
            parent = json.loads(bound_file(root, packet["parent_card"]))
            parent = next(r for r in parent["forecasts"] if r["event_id"] == row["event_id"])["provenance"]
        if "parent_package" in packet:
            matching = [e for e in parent.get("events", []) if e["event_id"] == row["event_id"]]
            if len(matching) == 1:
                season = matching[0].get("season", season)
        for entry in parent["source_fetches"]:
            sources.append(fetch_source(entry, cutoff, league))
    for team in trace.get("teams", []):
        sources.append(source(team["source_url"], team["captured_utc"], team["source"]["sha256"], cutoff, team["issued_utc"]))
    require(sources, "PROVENANCE_CONSUMED_SOURCES_MISSING")
    numeric = row.get("numerical_identity") or {}
    diagnostic = row.get("diagnostics") or {}
    fit_hash = numeric.get("fitted_state_sha256") or (trace.get("fit") or {}).get("sha256")
    if diagnostic.get("model_artifact_sha256") is not None and league == "nfl" and not fit_hash:
        require(diagnostic["model_artifact_sha256"] == fitted, "PROVENANCE_NFL_FIT_BINDING")
        fit_hash = fitted
    if league == "cbb" and card.get("model", {}).get("model_id") == model:
        require(fingerprint(card["model"]) == fitted, "PROVENANCE_CBB_MODEL_BINDING")
        fit_hash = fitted
        manifest = Path(root).parent / "inputs/manifest.json"
        if manifest.is_file() and card.get("input_manifest_sha256"):
            contents = bound_file(manifest.parent, {"path": manifest.name, "sha256": card["input_manifest_sha256"]})
            season = json.loads(contents).get("season", season)
    if league == "nfl" and (m := re.fullmatch(r"(\d{4})_\d{2}_[A-Z]+_[A-Z]+", row["event_id"])):
        season = int(m[1])
    engine = numeric.get("engine") or sim.get("engine") or diagnostic.get("simulation_model_id")
    if rng.get("scope") == "BINARY_NON_TIE_DIAGNOSTIC_NOT_INDEPENDENT_MODEL_VALIDATION":
        engine = engine or "BERNOULLI_WINNER_DIAGNOSTIC"
    if league == "mls" and sim.get("joint_scores") == "INDEPENDENT_POISSON_REGULATION":
        engine = engine or sim["joint_scores"]
    if league == "cbb" and sim.get("packed_pair_sha256") and card.get("model", {}).get("bank_sha256"):
        engine = engine or model  # The pinned native score-residual procedure supplies the paired draws.
    state = {"archived_model_state_config_hash": fitted, "fitted_state_sha256": fit_hash,
             "model_id": model, "runtime": runtime, "seed": rng["seed"], "rng": rng.get("rng") or sim.get("rng"),
             "engine": engine, "numerical_identity_sha256": numeric.get("identity_sha256"),
             "draw_count": rng.get("count", sim.get("n")), "season": season}
    # The semantic stochastic child may use a subset of the archived input snapshot
    # (notably MLB and WNBA). Its hash identifies that exact feature vector.
    if numeric:
        from pipelines.cards.semantic_identity import validate_numeric_parent
        numeric = validate_numeric_parent(row, league=league, cutoff=cutoff)
    numeric_snapshot = isinstance(snapshot, dict) and bool(snapshot) and all(type(v) in (float, int) for v in snapshot.values())
    vector_hash = numeric.get("feature_sha256") or (inputs if numeric_snapshot else None)
    if league == "nfl" and diagnostic.get("arm_feature_references"):
        refs = diagnostic["arm_feature_references"]
        arm = refs["arms"][diagnostic["selected_arm"]]
        names = arm["feature_names"]
        require(refs["model_artifact_sha256"] == fitted and arm["model_id"] == model and
                bool(names) and len(set(names)) == len(names) and diagnostic["features"] == snapshot,
                "PROVENANCE_SELECTED_NFL_ARM")
        vector_hash = fingerprint({name: snapshot[name] for name in names})
        if numeric.get("feature_sha256"):
            require(vector_hash == numeric["feature_sha256"], "PROVENANCE_SELECTED_NFL_FEATURES")
    return {"event_id": row["event_id"], "model_id": model,
            "numeric_feature_vector_sha256": vector_hash,
            "availability_fit_sha256": (trace.get("fit") or {}).get("sha256"),
            "availability_run_id": trace.get("numerical_run_id"),
            "reconciled_fixture": row.get("schedule_reconciliation"), "input_snapshot_hash": inputs,
            "state": state, "state_and_runtime_sha256": fingerprint(state),
            "cutoff_utc": cutoff, "issue_utc": issued, "start_utc": row["start_time_utc"],
            "availability_observations": observations or trace.get("teams", []),
            "source_ids": sorted({fingerprint(s) for s in sources})}, sources


def evidence(card, root, producer, *, shared_sources=(), verified=None):
    """Use the forecast writer clocks, even when the reader is running after the event."""
    check_producer(producer)
    rows, sources, failures = [], {}, []
    for row in card["forecasts"]:
        if row.get("forecast_status") != "FORECAST_GENERATED":
            continue
        try:
            item, used = fixture(card, row, root, producer["runtime"], shared_sources)
            if verified is not None:
                require(item["event_id"] in verified, "PROVENANCE_UNVERIFIED_FIXTURE")
            rows.append(item)
            sources.update((fingerprint(s), s) for s in used)
        except (KeyError, ValueError, OSError, TypeError, AttributeError, StopIteration) as exc:
            failures.append({"gate": "provenance", "event_id": row.get("event_id"), "reason": str(exc)})
    if failures:
        raise AdmissionError("PROVENANCE_INCOMPLETE", failures)
    return {"schema": "sports.forecast_provenance.v1", "league": card["league"].lower(),
            "date": card.get("card_date") or card.get("date"), "producer": producer,
            "card_content_sha256": fingerprint(card), "fixtures": rows, "sources": sources,
            "action_authority": False}


def stage_evidence(stage_root, receipt, card):
    shared = cbb_sources(stage_root, card) if receipt["stage"] == "cbb" else []
    root = stage_root / Path(receipt["card"]).parent
    record = evidence(card, root, receipt["producer"], shared_sources=shared,
                      verified=set(receipt["verified_event_ids"]))
    record["native_code"] = {k: receipt[k] for k in ("required_checkout_sha", "reviewed_seed_id",
                             "required_trace_wrapper_sha256", "cbb_code_sha", "cbb_identity_mapping") if k in receipt}
    return record


def native_prewrite(card, output):
    """Only a prospective writer emits this sidecar. Reading an archive never backdates one."""
    from scripts.card_admission import prewrite
    failures = []
    producer = execution()
    try:
        checks = prewrite(card, output)
    except AdmissionError as exc:
        failures.extend(exc.findings or [{"gate": "admission", "reason": str(exc)}])
    try:
        record = evidence(card, output, producer)
    except AdmissionError as exc:
        failures.extend(exc.findings or [{"gate": "provenance", "reason": str(exc)}])
    if failures:
        from scripts.daily_card_workflow import write
        write(output / "admission-refusal.json", {"date": card.get("card_date") or card.get("date"),
              "league": card["league"], "producer": producer, "status": "BLOCKED",
              "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
              "failures": failures, "action_authority": False})
        raise AdmissionError("NATIVE_PREFLIGHT_REFUSED", failures)
    record["gates"] = checks
    from scripts.recovery_capture import write_once
    write_once(output / "forecast-provenance.json", (json.dumps(record, sort_keys=True, indent=2,
               allow_nan=False) + "\n").encode())


def verify_native(card, root):
    record = json.loads((root / "forecast-provenance.json").read_bytes())
    producer = record["producer"]
    require(isinstance(producer["commit"], str) and re.fullmatch("[0-9a-f]{40}", producer["commit"])
            and producer["execution"] in {"local", "github_actions"}, "NATIVE_PROVENANCE_PRODUCER")
    from scripts.card_admission import prewrite
    expected = evidence(card, root, producer)
    expected["gates"] = prewrite(card, root)
    require(expected == record, "NATIVE_PROVENANCE_READBACK")
    return record


def stage_findings(league, root, receipt):
    """Retain the producer's separate data, fit, coverage and product failures."""
    findings = []
    def failed(gate, event, reason):
        findings.append({"stage": league, "gate": gate, "event_id": event, "reason": reason})

    for item in receipt.get("gate_failures", []):
        findings.append({**item, "stage": league})
    for item in receipt.get("fixture_dispositions", []):
        if item["disposition"] not in {"FORECAST_GENERATED", "OUTSIDE_VERIFIED_D1_PAIR"}:
            failed("coverage", item["event_id"], item["disposition"])
    if receipt.get("availability_holds"):
        from scripts.daily_card_workflow import read, inside
        holds = read(inside(root, receipt["availability_holds"]))
        for hold in holds:
            failed("availability", hold["event_id"], hold["reason"])
            if (detail := hold.get("source_hold")) and detail.get("reason") != hold["reason"]:
                failed("availability", hold["event_id"], detail["reason"])
    if receipt.get("nfl_product_index"):
        index = json.loads(bound_file(root, {"path": receipt["nfl_product_index"],
                                             "sha256": receipt["nfl_product_index_sha256"]}))
        for hold in index["holds"]:
            failed("official_injuries" if hold["product"] == "total" else "coverage",
                   hold["event_id"], hold["product"] + ": " + hold["reason"])
    return findings


def visible_binding(rows):
    from scripts.visible_card import COLUMNS
    return fingerprint(sorted(({key: row.get(key) for key, _ in COLUMNS} for row in rows),
                              key=lambda r: (r["league"], r["event_id"])))


def publication(day, producer, records, rows, stage_receipts=None, *, assembled_at=None):
    check_producer(producer)
    assembled_at = assembled_at or datetime.now(timezone.utc).isoformat()
    stamp(assembled_at)
    fixtures = {league: {f["event_id"]: f for f in value["fixtures"]} for league, value in records.items()}
    gates = []
    for row in sorted(rows, key=lambda r: (r["league"], r["event_id"])):
        league, event = row["league"], row["event_id"]
        entry = fixtures.get(league, {}).get(event)
        if row["verified_pregame"] or row.get("native_status") == "FORECAST_GENERATED":
            require(entry is not None, "PUBLICATION_MISSING_FIXTURE:" + event)
        result = {"league": league, "event_id": event, "verified_pregame": row["verified_pregame"],
                  "display": "PASS", "winner_score": row["score_comparison"],
                  "official_injuries": "NOT_APPLICABLE", "numerical_availability": "NOT_APPLICABLE"}
        if entry is not None:
            require(entry.get("source_ids") and all(key in records[league]["sources"] for key in entry["source_ids"]),
                    "PUBLICATION_FIXTURE_SOURCES:" + event)
        if entry and league in {"nba", "nhl"}:
            require(entry.get("availability_observations") and entry.get("availability_fit_sha256")
                    and entry.get("availability_run_id") and entry.get("numeric_feature_vector_sha256"),
                    "PUBLICATION_UNBOUND_AVAILABILITY:" + event)
            result["numerical_availability"] = {"status": "PASS", "input_snapshot_hash": entry["input_snapshot_hash"],
                                              "fit_sha256": entry["availability_fit_sha256"],
                                              "run_id": entry["availability_run_id"]}
        if entry and league == "nfl":
            totals = [r for r in row.get("nfl_contract_receipts", []) if r["product"] == "total"]
            if totals:
                result["official_injuries"] = {"status": "PASS", "products": totals}
            elif entry["availability_observations"]:
                result["official_injuries"] = {"status": "PASS", "observations": entry["availability_observations"]}
        gates.append(result)
    return {"schema": "sports.card_publication.v1", "date": day, "assembled_at_utc": assembled_at, "assembler": producer, "stages": records,
            "stage_manifests": {label: s["stage_manifest_sha256"] for label,s in (stage_receipts or {}).items()},
            "gates": {"coverage": {"status": "PASS", "stages": {k: v["status"] for k,v in (stage_receipts or {}).items()}},
                      "fixtures": gates}, "display_rows_sha256": visible_binding(rows), "action_authority": False}


def check_render_input(output, day, rows):
    path = Path(output) / "provenance.json"
    require(path.is_file(), "PUBLICATION_PROVENANCE_MISSING")
    report = json.loads(path.read_bytes())
    expected = publication(day, assembler_for_readback(report), report["stages"], rows,
                           assembled_at=report["assembled_at_utc"])
    require(report["gates"]["fixtures"] == expected["gates"]["fixtures"], "PUBLICATION_GATE_BINDING")
    require(report["schema"] == "sports.card_publication.v1" and report["date"] == day
            and report["action_authority"] is False and report["gates"]["coverage"]["status"] == "PASS"
            and report["display_rows_sha256"] == visible_binding(rows), "PUBLICATION_PROVENANCE_MISMATCH")


def weekly_nfl_readback(inputs, stages, day, run_id, attempt):
    """Verify the independent source artifact against its original run and frozen schedule."""
    from scripts import daily_card_workflow as daily
    from scripts.card_admission import NFL_EDITION_TTL
    from scripts.nfl_official_status import issued_at

    root = inputs / "nfl-weekly-status"
    if not root.exists() and stages["nfl"]["status"] == "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE":
        return {"status": "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"}, []
    require(root.is_dir(), "NFL_WEEKLY_CAPTURE_MISSING")
    daily.verify_manifest(root, "stage_manifest.json")
    capture = daily.read(root / "capture_result.json")
    op = stages["raw-operational"]
    require(op["status"] == "ACQUIRED" and (capture["date"], capture["run_id"], capture["run_attempt"])
            == (op["date"], op["run_id"], op["run_attempt"]) == (day, run_id, attempt)
            and op["code_sha"] == capture["source_code_sha"] and re.fullmatch("[a-f0-9]{40}", op["code_sha"])
            and (os.getenv("GITHUB_ACTIONS") != "true" or op["code_sha"] == os.getenv("GITHUB_SHA"))
            and capture["schema"] == "sports.daily_nfl_weekly_status_capture.v1"
            and all(capture[k] is False for k in ("action_authority", "weekly_status_input_consumed",
                                                  "corrected_totals_produced", "team_availability_completeness_verified")),
            "NFL_WEEKLY_CAPTURE_RUN_BINDING")
    name = f"evidence-raw-operational-{day}-{run_id}-{attempt}"
    require(op["artifact"] == name, "NFL_WEEKLY_OPERATIONAL_ARTIFACT_IDENTITY")
    op_root = inputs / name
    require(daily.digest(op_root / "stage_manifest.json") == op["stage_manifest_sha256"]
            and (not capture.get("operational_stage_manifest_sha256") or
                 capture["operational_stage_manifest_sha256"] == op["stage_manifest_sha256"]),
            "NFL_WEEKLY_OPERATIONAL_MANIFEST_BINDING")
    stage_files = daily.read(op_root / "stage_manifest.json")
    original_stage = json.loads(bound_file(op_root, {"path": "stage_receipt.json", "sha256": stage_files["stage_receipt.json"]}))
    require(original_stage["stage"] == "raw-operational" and original_stage["action_authority"] is False
            and all(original_stage[k] == op[k] for k in ("status", "date", "run_id", "run_attempt", "code_sha",
                                                          "bundle_manifest_sha256")), "NFL_WEEKLY_OPERATIONAL_RECEIPT")
    evidence = {"status": capture["status"], "capture_manifest_sha256": daily.digest(root / "stage_manifest.json"),
                "operational_stage_manifest_sha256": op["stage_manifest_sha256"], "commit": capture["source_code_sha"],
                "run_id": run_id, "run_attempt": attempt, "weekly_status_input_consumed": False}
    if capture["status"] == "HELD_SOURCE_UNVERIFIED":
        return evidence, [{"stage": "nfl", "gate": "official_injuries", "reason": "HELD_SOURCE_UNVERIFIED",
                           "detail": capture["reason"], **evidence}]
    base = op_root / day / "operational"
    require(capture["operational_stage_manifest_sha256"] == op["stage_manifest_sha256"] and
            daily.digest(base / "manifest.json") == op["bundle_manifest_sha256"], "NFL_WEEKLY_SCHEDULE_MANIFEST")
    games, schedule, _, season, _ = daily.nfl_schedule(base, day, cutoff=stamp(capture["started_at_utc"]))
    require(capture["schedule_sha256"] == schedule["sha256"] and season == capture["season"], "NFL_WEEKLY_SCHEDULE_IDENTITY")
    if not games:
        require(capture["status"] == "NO_REGULAR_SEASON_FIXTURES" and capture["fixtures"] == []
                and not capture.get("descriptor"), "NFL_WEEKLY_EMPTY_SCHEDULE")
        return evidence, []
    expected = f"https://www.nfl.com/news/nfl-week-{capture['week']}-injury-report-{season}-season"
    require(capture["scheduled_fixtures"] == games and {g["week"] for g in games} == {capture["week"]}
            and capture["expected_url"] == expected and capture["descriptor"] == "weekly/manifest.json",
            "NFL_WEEKLY_FIXTURE_BINDING")
    descriptor = json.loads(bound_file(root, {"path": capture["descriptor"], "sha256": capture["descriptor_sha256"]}))
    raw = bound_file(root / "weekly", descriptor["source"])
    receipt = json.loads(bound_file(root / "weekly", descriptor["receipt"]))
    edition = issued_at(raw)
    fetched = stamp(receipt["fetched_utc"])
    require(descriptor["receipt"]["sha256"] == capture["receipt_sha256"]
            and descriptor["source"]["sha256"] == capture["source_sha256"] == receipt["sha256"]
            and receipt["status"] == 200 and receipt["url"] == expected
            and f'<link rel="canonical" href="{expected}"'.encode() in raw
            and (edition, receipt["start_utc"], receipt["fetched_utc"]) ==
                (capture["issued_at_utc"], capture["requested_at_utc"], capture["fetched_at_utc"])
            and stamp(edition) <= fetched and stamp(capture["started_at_utc"]) <= stamp(receipt["start_utc"])
            <= fetched <= stamp(capture["finished_at_utc"]), "NFL_WEEKLY_OFFICIAL_SOURCE_BINDING")
    expected_status = "HELD_STALE_EDITION" if fetched - stamp(edition) > NFL_EDITION_TTL else "CAPTURED_SOURCE_ONLY"
    fixtures = [{"event_id": g["event_id"], "start_time_utc": g["start_time_utc"],
                 "captured_before_scheduled_start": fetched < stamp(g["start_time_utc"])} for g in games]
    require(capture["status"] == expected_status and capture["fixtures"] == fixtures, "NFL_WEEKLY_CAPTURE_DISPOSITION")
    # Receipts predating per-game checks retain their original schema.
    # Always replay the clock gate below, independently of supplied checks.
    if "kickoff_checks" in capture:
        from scripts.daily_nfl_status_capture import kickoff_checks
        require(capture["kickoff_checks"] == kickoff_checks(games, edition, fetched),
                "NFL_WEEKLY_KICKOFF_CLOCK_MISMATCH")
    evidence.update(source_url=expected, observed_utc=edition, retrieved_utc=receipt["fetched_utc"],
                    source_sha256=capture["source_sha256"], receipt_sha256=capture["receipt_sha256"],
                    schedule_sha256=schedule["sha256"])
    findings = []
    for fixture in fixtures:
        if not fixture["captured_before_scheduled_start"]:
            reason = "NFL_WEEKLY_CAPTURE_AFTER_START"
        elif stamp(fixture["start_time_utc"]) - stamp(edition) > NFL_EDITION_TTL:
            reason = "NFL_REPORT_EDITION_STALE"
        else:
            continue
        findings.append({"stage": "nfl", "gate": "official_injuries", "reason": reason, **fixture, **evidence})
    return {**evidence, "fixtures": fixtures}, findings
