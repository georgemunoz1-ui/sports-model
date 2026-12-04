#!/usr/bin/env python3
"""Run the reviewed NFL research procedure with a recovered, independently pinned seed.

The native checkout is immutable. New state descendants use fresh captured sources.
This helper grants no canonical registration, publication, promotion or wagering.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CHECKOUT_SHA = "4b6422951165834aa2216a332fc5a4849222ca20"
SEED_ID = "72faec9a724ccb04fa3eb90d953a0b884874dc81fb73b9abc0d4ea5548b7ab67"
SEED_GZIP_SHA256 = "a2e659fe87ee4c9cccd0dac2c03927c9d5daa485ed244a73b51aa8b3e385b60d"
PROVENANCE_SHA256 = "dbe3f6e5ca02e0dd64cf398e7ceded2befcc968a90ab2c3ad364a2d3ac127619"
SEED_BYTES = 9400354
WRAPPER_SHA256 = "d24ee6c5b9d4ec1cdcaa4e5b5d0b04590dffda6731a17cba77d8ef5a288e7928"
MODEL_FILE_SHA256 = "a1fc0436a3e3d4f76d7b7fe9b480314fbb20804e3b9d29288f64913935a80322"
MODEL_SHA256 = "c1cdf49dbb1a98bbf2b3d4286042a316c132dc7d472f3138c3bbbb1e0cb1c3cd"
MODEL_ID = "nfl.integrated_context.qb.v1.research"
CODE_PINS = {
    "assimilation.py": "9cfe2af178382326741be0197e2f19f84e32c132014a4677b55506919c052898",
    "base_features.py": "f017a95578e056c1da799aaf29d218bf46bd480fbb4d214ecaad120f7f88cf68",
    "qb_assimilation.py": "33667fa0375a1d151ec2a450c497e219cc0d099472e603f1ad6d4814abfef51c",
    "starter_adjudication.py": "fe842a3dfee5f959502c7ea43fbe235483019e09b6154e444cbe6fefe3c8bce8",
    "weekly_state.py": "41e87fa081cbc2fe7625571f3a46f797bdaecc0dad9329676fea805059c6f71f",
}
SOURCE_BASE = "https://github.com/nflverse/nflverse-data/releases/download/pbp/"


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def verified_seed(seed_dir):
    """Use code-owned trust pins, never a hash supplied by the candidate packet."""
    seed_dir = Path(seed_dir)
    archive, provenance = seed_dir / "reviewed-seed.json.gz", seed_dir / "provenance.json"
    if any(p.is_symlink() or not p.is_file() for p in (archive, provenance)):
        raise ValueError("NFL_REVIEWED_SEED_FILES_REQUIRED")
    provenance_bytes = provenance.read_bytes()
    if sha256(provenance_bytes) != PROVENANCE_SHA256:
        raise ValueError("NFL_SEED_PROVENANCE_PIN_MISMATCH")
    record = json.loads(provenance_bytes)
    compressed = archive.read_bytes()
    if sha256(compressed) != SEED_GZIP_SHA256:
        raise ValueError("NFL_SEED_ARCHIVE_PIN_MISMATCH")
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        raw = stream.read(SEED_BYTES + 1)
    if len(raw) != SEED_BYTES or sha256(raw) != SEED_ID:
        raise ValueError("NFL_SEED_NATIVE_PIN_MISMATCH")
    seed = json.loads(raw)
    if (seed.get("kind") != "seed" or seed.get("completed_week") != 0
            or seed.get("season") != 2026 or seed.get("consumed_game_ids") != []
            or seed.get("code") != CODE_PINS or seed.get("model_sha256") != MODEL_SHA256
            or seed.get("action_authority") is not False or seed.get("research_only") is not True
            or record.get("seed_id") != SEED_ID or record.get("native_code_commit") != CHECKOUT_SHA):
        raise ValueError("NFL_SEED_IDENTITY_CONTRACT")
    return raw, record


def restore_seed(seed_dir, destination):
    raw, record = verified_seed(seed_dir)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "objects").mkdir()
    with (destination / "objects" / (SEED_ID + ".json")).open("xb") as stream:
        stream.write(raw)
    with (destination / "HEAD").open("x") as stream:
        stream.write(SEED_ID + "\n")
    (destination / "LOCK").touch(exist_ok=False)
    return record


def verify_checkout(checkout):
    checkout = Path(checkout).resolve()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if head != CHECKOUT_SHA:
        raise ValueError("NFL_RESEARCH_CHECKOUT_PIN_MISMATCH")
    changed = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=checkout, text=True)
    if changed.strip():
        raise ValueError("NFL_NATIVE_CHECKOUT_MODIFIED")
    for filename, expected in CODE_PINS.items():
        path = checkout / "models/nfl/contextual" / filename
        if path.is_symlink() or sha256(path.read_bytes()) != expected:
            raise ValueError("NFL_NATIVE_SOURCE_PIN_MISMATCH:" + filename)
    model = checkout / "data/nfl/contextual_v1/model_packed.json"
    if model.is_symlink() or sha256(model.read_bytes()) != MODEL_FILE_SHA256:
        raise ValueError("NFL_SELECTED_MODEL_FILE_PIN_MISMATCH")
    return checkout


def verified_wrapper(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("NFL_VERIFIED_TRACE_WRAPPER_REQUIRED")
    raw = path.read_bytes()
    if sha256(raw) != WRAPPER_SHA256:
        raise ValueError("NFL_TRACE_WRAPPER_PIN_MISMATCH")
    return raw


def verify_runtime_origins(checkout):
    """Refuse imports from main or another research checkout in this worker."""
    checkout = Path(checkout).resolve()
    for name, module in tuple(sys.modules.items()):
        if name.split(".", 1)[0] not in {"models", "pipelines", "sports", "scripts"}:
            continue
        locations = list(getattr(module, "__path__", []))
        if getattr(module, "__file__", None):
            locations.append(module.__file__)
        if any(not Path(path).resolve().is_relative_to(checkout) for path in locations):
            raise ValueError("NFL_MIXED_RUNTIME_IMPORT:" + name)


def load_common(checkout):
    # Import the orchestration utilities under a standalone name, without opening
    # a main-tree scripts namespace. Its module-level imports are stdlib only.
    spec = importlib.util.spec_from_file_location("_daily_nfl_common", ROOT / "scripts/daily_card_workflow.py")
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    excluded = {ROOT.resolve(), (ROOT / "scripts").resolve(), Path(checkout).resolve()}
    sys.path[:] = [str(checkout)] + [p for p in sys.path
                                   if Path(p or os.getcwd()).resolve() not in excluded]
    verify_runtime_origins(checkout)
    return common


def run_command(label, args, checkout, output, env, timeout=1200):
    commands = output / "commands"
    commands.mkdir(exist_ok=True)
    stdout, stderr = commands / (label + ".stdout.log"), commands / (label + ".stderr.log")
    record = {"argv": list(map(str, args)), "cwd": str(checkout), "started_at_utc": utc_now()}
    print("NFL_NATIVE", json.dumps(record["argv"]), flush=True)
    try:
        with stdout.open("x") as out, stderr.open("x") as err:
            result = subprocess.run(args, cwd=checkout, env=env, stdout=out, stderr=err,
                                    timeout=timeout, check=False)
        record["returncode"] = result.returncode
    except subprocess.TimeoutExpired:
        record.update(returncode=None, failure="NATIVE_COMMAND_TIMEOUT")
    finally:
        record.update(finished_at_utc=utc_now(), stdout_sha256=sha256(stdout.read_bytes()),
                      stderr_sha256=sha256(stderr.read_bytes()))
        write_json(commands / (label + ".receipt.json"), record)
    if record["returncode"] != 0:
        # Full native error remains in immutable per-command logs.
        print(stderr.read_text()[-6000:], file=sys.stderr, flush=True)
        raise RuntimeError("NFL_NATIVE_COMMAND_FAILED:" + label + ":" + str(record["returncode"]))
    return stdout


def check_starter_identities(games, plays, seed, cutoff):
    """Compare every historical starter with the same team's qualifying native plays."""
    from models.nfl.contextual.starter_adjudication import apply as adjudicate

    teams = games.set_index("game_id")
    for field in ("season", "week", "home_team", "away_team"):
        expected = plays.game_id.map(teams[field])
        invalid = plays[expected.isna() | plays[field].ne(expected)]
        if not invalid.empty:
            raise ValueError(f"NFL_PBP_IDENTITY:{invalid.iloc[0].game_id}:{field}")
    nonregular = plays[plays.season_type.ne("REG")]
    if not nonregular.empty:
        raise ValueError(f"NFL_PBP_IDENTITY:{nonregular.iloc[0].game_id}:season_type")

    # This is the immutable weekly reducer's EPA/dropback filter. Leave its QB
    # update and separately reviewed nominal/active-starter adjudications intact.
    drops = plays[(plays.qb_dropback == 1) & (plays.qb_kneel != 1) & (plays.qb_spike != 1)
                  & plays.epa.notna() & plays.passer_player_id.notna()]
    invalid_team = drops[drops.posteam.ne(drops.home_team) & drops.posteam.ne(drops.away_team)]
    if not invalid_team.empty:
        raise ValueError(f"NFL_PBP_IDENTITY:{invalid_team.iloc[0].game_id}:posteam")
    shared = drops.groupby(["game_id", "passer_player_id"]).posteam.nunique()
    if shared.gt(1).any():
        event, passer = shared[shared.gt(1)].index[0]
        raise ValueError(f"NFL_PBP_IDENTITY:{event}:multiple_passer_teams:{passer}")
    observed = {key: part.passer_player_id.value_counts().to_dict()
                for key, part in drops.groupby(["game_id", "posteam"])}
    resolved = adjudicate(games, plays, seed.get("starter_adjudications", []), cutoff)
    rows = []
    for game in resolved.to_dict("records"):
        for side in ("away", "home"):
            team = game[side + "_team"]
            starter = game[side + "_active_qb_id"]
            passers = observed.get((game["game_id"], team), {})
            nominal = teams.at[game["game_id"], side + "_qb_id"]
            rows.append({"game_id": game["game_id"], "week": int(game["week"]), "team": team,
                         "schedule_starter": nominal if isinstance(nominal, str) else None,
                         "active_starter": starter if isinstance(starter, str) else None,
                         "qualifying_dropbacks_by_passer": passers,
                         "matched": isinstance(starter, str) and starter in passers})
    return rows


def preflight_weekly_identities(output, schedule, pbp_path, pbp_receipt, seed, target_week, cutoff):
    """Check the entire requested range before the first native advance can publish a HEAD."""
    from models.nfl.contextual import weekly_state as ws

    season = seed["season"]
    first = seed["completed_week"] + 1
    receipt = {"schema": "nfl.prior_week_identity_check.v1", "season": season,
               "first_week": first, "through_week": target_week - 1, "checked_at_utc": cutoff,
               "schedule_sha256": schedule["receipt"]["sha256"], "pbp_sha256": pbp_receipt["sha256"],
               "native_code_sha": CHECKOUT_SHA, "seed_id": SEED_ID, "status": "BLOCKED"}
    path = output / "prior_week_identities.json"
    try:
        full_schedule = ws._schedule(schedule, season, cutoff)
        games = full_schedule[full_schedule.week.between(first, target_week - 1)]
        pbp = ws._frame(ws.capture(pbp_path, pbp_receipt), cutoff, SOURCE_BASE + pbp_path.name)
        # The union catches both a known event bearing the wrong week and an
        # unknown event purporting to belong to one of the completed weeks.
        in_scope = (pbp.season.eq(season) & pbp.season_type.eq("REG")
                    & pbp.week.between(first, target_week - 1))
        plays = pbp[in_scope | pbp.game_id.isin(games.game_id)]
        rows = check_starter_identities(games, plays, seed, cutoff)
        receipt["team_sides"] = rows
        conflicts = [row for row in rows if not row["matched"]]
        if conflicts:
            keys = ",".join(f"{r['game_id']}/{r['team']}" for r in conflicts)
            raise ValueError("NFL_STARTER_DROPBACK_BINDING:" + keys)
    except (KeyError, ValueError) as exc:
        receipt["reason"] = str(exc)
        write_json(path, receipt)
        raise
    receipt["status"] = "MATCHED"
    write_json(path, receipt)
    return sha256(path.read_bytes())


def execute(day, inputs, output, checkout):
    checkout = verify_checkout(checkout)
    d = load_common(checkout)
    d.validate_date(day)
    root = Path(inputs).resolve() / "operational"
    output = Path(output).resolve()
    d.verify_manifest(root)
    games, schedule_receipt, schedule, season, census = d.nfl_schedule(root, day)
    verify_runtime_origins(checkout)
    write_json(output / "schedule.json", {"date": day, "games": games, **census})
    identity = {"nfl_code_sha": CHECKOUT_SHA, "nfl_trace_wrapper_sha256": WRAPPER_SHA256,
                "model_id": MODEL_ID, "model_artifact_sha256": MODEL_SHA256,
                "independent_full_slate_census_verified": False, "market_comparison": "NOT_PERFORMED"}
    if not games:
        return {"status": "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", "native_scheduled": 0,
                "native_forecast_count": 0, "scope": "NFL_REGULAR_SEASON", **identity, **census}
    future = [g for g in games if d.instant(g["start_time_utc"]) > d.now()]
    already_started = sorted(g["event_id"] for g in games if g not in future)
    if not future:
        return {"status": "POST_START_NO_NEW_FORECAST", "native_scheduled": len(games),
                "native_forecast_count": 0, "post_start_event_ids": already_started, **identity, **census}
    if {g["gameday"] for g in future} != {day} or len({g["week"] for g in future}) != 1:
        raise ValueError("NFL_PACIFIC_EASTERN_OR_WEEK_SCOPE_CONFLICT")
    if season != 2026:
        raise ValueError("NFL_REVIEWED_SEED_SEASON_REVIEW_REQUIRED")
    configured_seed = os.getenv("NFL_WEEKLY_STATE_SEED_SHA256")
    if configured_seed and configured_seed != SEED_ID:
        raise ValueError("NFL_INDEPENDENT_SEED_PIN_CONFLICT")
    seed_dir = ROOT / "data/nfl/recovery_seed_20261122"
    provenance = restore_seed(seed_dir, output / "state")
    write_json(output / "seed_provenance.json", provenance)
    wrapper_bytes = verified_wrapper(ROOT / "scripts/daily_nfl_verified_inference.py")
    wrapper = checkout / "scripts/daily_nfl_verified_inference.py"
    # A distinct reviewed wrapper; no existing native file is replaced.
    with wrapper.open("xb") as stream:
        stream.write(wrapper_bytes)
    env = {**os.environ, "NFL_WEEKLY_STATE_SEED_SHA256": SEED_ID,
           "PYTHONPATH": str(checkout), "PYTHONDONTWRITEBYTECODE": "1"}
    for label, script in (("advance-help", checkout / "scripts/advance_nfl_weekly_state.py"),
                          ("prepare-help", checkout / "scripts/prepare_nfl_weekly_events.py"),
                          ("wrapper-help", wrapper)):
        run_command(label, [sys.executable, str(script), "--help"], checkout, output, env)
    from models.nfl.contextual import weekly_state as ws
    from models.nfl.contextual.model import load_artifact
    from models.nfl.contextual.recovered_inference import digest
    from pipelines.cards.selection import select
    verify_runtime_origins(checkout)
    model = load_artifact(checkout / "data/nfl/contextual_v1/model_packed.json")
    if digest(model) != MODEL_SHA256 or select("nfl")["default_model_id"] != MODEL_ID:
        raise ValueError("NFL_SELECTED_MODEL_IDENTITY_CONFLICT")
    store = output / "state"
    state_id = SEED_ID
    state = ws.load_verified(store, state_id, model, d.now().isoformat(), SEED_ID)
    week = future[0]["week"]
    if week <= state["completed_week"] + 1:
        raise ValueError("NFL_FRESH_PRIOR_WEEK_ADVANCE_REQUIRED")
    filename = "play_by_play_" + str(season) + ".csv"
    pbp_path, pbp_receipt = d.nfl_source(root, filename, SOURCE_BASE + filename)
    schedule_path, _ = d.nfl_source(root, "games.csv", d.NFL_URL)
    receipts = output / "source_receipts"
    write_json(receipts / "schedule.json", schedule_receipt)
    write_json(receipts / "pbp.json", pbp_receipt)
    write_json(output / "input_binding.json", {
        "operational_manifest_sha256": d.digest(root / "manifest.json"),
        "schedule_sha256": schedule_receipt["sha256"], "pbp_sha256": pbp_receipt["sha256"],
        "schedule_retrieved_at_utc": schedule_receipt["retrieved_at_utc"],
        "pbp_retrieved_at_utc": pbp_receipt["retrieved_at_utc"],
        "seed_id": SEED_ID, "native_code_sha": CHECKOUT_SHA,
        "chain_policy": "NEW_DESCENDANTS_FROM_RETAINED_REVIEWED_SEED_WITH_FRESH_PRIOR_WEEK_SOURCES"})
    identity["prior_week_identities_sha256"] = preflight_weekly_identities(
        output, schedule, pbp_path, pbp_receipt, state, week, d.now().isoformat())
    # The native CLI verifies the full independent week census, source chronology,
    # finals, starter adjudications and every preceding transition. No partial week.
    for completed_week in range(1, week):
        log = run_command("advance-week-" + str(completed_week), [
            sys.executable, str(checkout / "scripts/advance_nfl_weekly_state.py"),
            "--store", str(store), "--schedule", str(schedule_path),
            "--schedule-receipt", str(receipts / "schedule.json"),
            "--parent-id", state_id, "--seed-id", SEED_ID,
            "--pbp", str(pbp_path), "--pbp-receipt", str(receipts / "pbp.json"),
            "--week", str(completed_week)], checkout, output, env)
        response = json.loads(log.read_text().strip().splitlines()[-1])
        state_id = response["state_id"]
        if (response.get("action_authority") is not False or response.get("research_only") is not True
                or (store / "HEAD").read_text().strip() != state_id):
            raise ValueError("NFL_ADVANCE_RECEIPT_BINDING")
    state = ws.load_verified(store, state_id, model, d.now().isoformat(), SEED_ID)
    if state["completed_week"] != week - 1 or state["season"] != season:
        raise ValueError("NFL_STATE_WRONG_SEASON_OR_WEEK")
    d.retain_nfl_schedule(state, root, output / "state_source")
    write_json(output / "state_binding.json", {"state_id": state_id, "seed_id": SEED_ID,
               "completed_week": state["completed_week"], "consumed_games": len(state["consumed_game_ids"]),
               "native_code_sha": CHECKOUT_SHA, "new_descendant_chain": True,
               "continued_nov22_week10_tip": False, "selected_model_changed": False})
    run_command("fresh-native-inference", [sys.executable, str(wrapper),
        "--store", str(store), "--state-id", state_id, "--seed-id", SEED_ID,
        "--source-bundles", str(output / "state_source"), "--date", day,
        "--output", str(output / "card"), "--simulations", str(d.DRAWS)], checkout, output, env)
    path = output / "card/diagnostic_card.json"
    native = d.read(output / "card/fresh_run_receipt.json")
    if (native.get("forecast_consumption_verified") is not True or native.get("state_id") != state_id
            or native.get("seed_id") != SEED_ID or native.get("model_refitted") is not False
            or native.get("defaults_changed") is not False or native.get("action_authority") is not False
            or native.get("market_overlay_enabled") is not False):
        raise ValueError("NFL_NATIVE_CONSUMPTION_OR_AUTHORITY_UNVERIFIED")
    result = d.verify_draws(path, day, "nfl", expected_model=MODEL_ID)
    expected = {g["event_id"] for g in future}
    actual = set(result["verified_event_ids"])
    if actual - expected:
        raise ValueError("NFL_UNREQUESTED_FORECAST_IDENTITY")
    result["missing_pregame_ids"] = sorted(expected - actual)
    verify_runtime_origins(checkout)
    verify_checkout(checkout)
    result.update(status=d.native_status(result), card="card/diagnostic_card.json", state_id=state_id,
                  seed_id=SEED_ID, native_schedule_census=len(games), post_start_event_ids=already_started,
                  scope="NFL_REGULAR_SEASON_SELECTED_QB_REVIEWED_RECOVERY", **identity, **census)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.absolute()
    if output.is_symlink() or not output.is_dir() or any(output.iterdir()):
        raise ValueError("NFL_EMPTY_PRECREATED_STAGE_ROOT_REQUIRED")
    started = utc_now()
    try:
        result = execute(args.date, args.inputs, output, args.checkout)
    except Exception as exc:
        result = {"status": "BLOCKED_OR_FAILED", "reason": type(exc).__name__ + ":" + str(exc),
                  "native_forecast_count": 0, "retained_partial_outputs": True}
    result.update(schema="sports.daily_nfl_recovery.v1",
                  required_checkout_sha=CHECKOUT_SHA, reviewed_seed_id=SEED_ID,
                  required_trace_wrapper_sha256=WRAPPER_SHA256,
                  recovery_started_at_utc=started, recovery_finished_at_utc=utc_now(),
                  action_authority=False, official_units=0, qualification="NO_PICK",
                  canonical_registration=False, publication_eligibility="INELIGIBLE",
                  predictive_validation="HOLD", model_refitted=False, selected_default_changed=False)
    write_json(output / "recovery_result.json", result)
    print(json.dumps(result, indent=2), flush=True)
    return 0 if result["status"] in {"VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
