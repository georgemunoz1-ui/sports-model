"""Hosted Dec 16 FBS research rerun. Run from the workflow checkout root.

Use a separate clean checkout at bowl-research/ for the dated postseason
producer. Keep original calendar labels, research holds and both identities.
No quote lookup, registration, default edit, release or action path.
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

PR = "8f22cb2dc3c3d94d88976afd9fd96fce4bc2b046"
DAY = "2026-12-16"
EVENT = "CFB:401932016"
START = dt.datetime(2026, 12, 17, 0, 30, tzinfo=dt.timezone.utc)
PINS = {
    "scripts/prepare_cfb_current.py": "74822b31721afdb903ab929acc69e8234fd5c1c24b2dc024724e00a676ce85ec",
    "scripts/verify_cfb_consumption.py": "c865e35904a52319adac84b2ca819557e1462362c0a65d44f39cb0c813546d5e",
    "scripts/capture_model_recovery.py": "9d427ef154b40caace85ce54d22b8d524e25a738b049630b165551d63a8b1944",
    "scripts/run_cfb_joint_empirical.py": "37dec5c8f2120cfe641dfc0fb7dc0024e69846272b142e05894248e386d03583",
    "scripts/generate_card_force.py": "623f82ca3c23ae8777723228f30392c32295e7acdfc2c080e48c78af473c84d9",
    "data/cfb/model/CFB_V2_ACQUISITION_MANIFEST.json": "60d04db355011c70bf0a9911023b76a8e1745c6212257ce697f32088fc57f2e0",
    "data/cfb/model/cfb_v1_features.parquet": "30dc3cc56cb959cd36c184877525a32ee5d75416dd11cab82d90f980c1a46b90",
    "data/model_selection/defaults_v1.json": "8bbfb63ee0f8eeb99fc728fb25db3f1d9959c863ccb4f517abde058e3424b3eb",
}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(path):
    return json.loads(path.read_bytes())


def _save(path, value):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _clock():
    now = _now()
    _require(now < START, "POST_START")
    _require(now.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() == DAY,
             "LIVE_PACIFIC_DATE_REQUIRED")


def _acquire(source):
    # Invoked in an isolated Python process in the pinned checkout. Fetch only
    # the schedule files from the native recovery manifest, never all sports.
    from concurrent.futures import ThreadPoolExecutor
    from scripts.capture_model_recovery import binary
    spec = _load(Path("data/cfb/model/CFB_V2_ACQUISITION_MANIFEST.json"))
    base = "https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/"
    jobs = [(f["path"], base + spec["source"]["commit"] + "/" + f["path"], f["sha256"])
            for f in spec["files"]]
    jobs.append(("cfb_current.parquet", base + "main/schedules/parquet/cfb_schedules_2026.parquet", None))
    source.mkdir()
    with ThreadPoolExecutor(max_workers=5) as pool:
        receipts = list(pool.map(lambda job: binary(source, job), jobs))
    _save(source / "report.json", dict(created_at_utc=_now().isoformat(), source_capture_only=True,
                                      sources=[], binary_sources=receipts, action_authority=False))
    _require(len(receipts) == 26 and all(r["status"] == "CAPTURED" and
             _sha(source / r["path"]) == r["sha256"] for r in receipts), "CFB_ACQUIRE_REQUIRED")
    _save(source / "manifest.json", {str(p.relative_to(source)): _sha(p)
                                     for p in source.rglob("*") if p.is_file()})


def run(outdir):
    """Write an exclusive fbs subdirectory and preserve failures per arm."""
    import numpy as np
    import pandas as pd

    repo = Path.cwd().resolve()
    bowl = repo / "bowl-research"
    root = Path(outdir).resolve() / "fbs"
    root.mkdir(parents=True, exist_ok=False)
    from tempfile import mkdtemp
    scratch = Path(mkdtemp(dir=os.environ["RUNNER_TEMP"]))
    source, packages = scratch / "source", scratch / "packages"
    package = packages / "cfb/package.json"
    result = dict(event_id=EVENT, date=DAY, started_utc=_now().isoformat(), disposition="HOLD",
                  source_commit=PR, workflow_commit=os.getenv("GITHUB_SHA"), pins=PINS,
                  limitations=["MAIN_WEEK_1_CONFLICT", "NO_BOWL_VALIDATION",
                               "NO_PLAYER_OR_WEATHER_ADJUSTMENT", "ISOLATED_POSTSEASON_RESEARCH"],
                  arms={}, action_authority=False, prospective_registration=False,
                  publication_eligible=False, market_input=False)
    env = dict(os.environ, SPORTS_RESEARCH_PACKAGE_DIR=str(packages),
               SPORTS_SOURCE_BUNDLES=json.dumps([str(source)]))
    env.pop("PYTHONPATH", None)

    def execute(name, cwd, *args):
        _clock()
        with (scratch / (name + ".log")).open("xb") as stream:
            run_result = subprocess.run([sys.executable, "-B", *map(str, args)], cwd=cwd,
                                        env=env, stdout=stream, stderr=subprocess.STDOUT)
        _require(run_result.returncode == 0, name + "_EXIT_" + str(run_result.returncode))
        _clock()

    def incumbent():
        out = root / "incumbent"
        execute("winner", repo, "scripts/generate_card_force.py", "--league", "cfb",
                "--date", DAY, "--as-of-utc", _now().isoformat(), "--simulations", "100000",
                "--identity-semantics", "market_blind_numeric.v2", "--output-dir", out)
        row, = _load(out / "diagnostic_card.json")["forecasts"]
        _require(row["event_id"] == EVENT and row["forecast_status"] == "FORECAST_GENERATED"
                 and row["action_authority"] is False and row["model_id"] == pkg["model_id"]
                 and row["diagnostics"]["package_sha256"] == package_pin, "WINNER_BINDING")
        path = out / "draws/CFB_401932016.semantic-v2/winner_draws.npy"
        draws = np.load(path, allow_pickle=False)
        _require(draws.shape == (100000,) and np.isin(draws, [0, 1]).all() and
                 hashlib.sha256(draws.tobytes()).hexdigest() == row["simulation"]["binary"]["sha256"],
                 "WINNER_STREAM")
        return dict(status="DIAGNOSTIC", model_id=row["model_id"], n=len(draws),
                    home_count=int(draws.sum()), draws_sha256=_sha(path), product="winner_only")

    def joint():
        out = root / "joint"
        execute("joint", bowl, "scripts/run_cfb_joint_empirical.py", "--features",
                "data/cfb/model/cfb_v1_features.parquet", "--history", source / "binary/schedules/parquet",
                "--output", out, "--package", package, "--date", DAY)
        row, = _load(out / "forecast/board.json")["forecasts"]
        _require(row["event"] == event and row["action_authority"] is False and
                 row["package_sha256"] == package_pin and row["market_comparison"] is None,
                 "JOINT_BINDING")
        folder = out / "forecast/draws/CFB_401932016"
        files = [folder / "score_support.npy", folder / "score_draws.npy"]
        support, draws = [np.load(path, allow_pickle=False) for path in files]
        for a, n, digest in ((support, 256, row["trace"]["distribution_sha256"]),
                             (draws, 100000, row["simulation_metadata"]["draw_sha256"])):
            _require(a.shape == (n, 2) and a.dtype == np.dtype("<i4") and (a >= 0).all()
                     and (a[:, 0] != a[:, 1]).all() and hashlib.sha256(a.tobytes()).hexdigest() == digest,
                     "JOINT_STREAM")
        _require(set(map(tuple, draws)) <= set(map(tuple, support)), "DRAW_OUTSIDE_JOINT_SUPPORT")
        return dict(status="DIAGNOSTIC", model_id=row["model_id"], n=len(draws),
                    support_sha256=_sha(files[0]), draws_sha256=_sha(files[1]), product="joint_scores")

    try:
        _require(os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("GITHUB_RUN_ID"), "HOSTED_ONLY")
        _clock()
        for cwd, expected in ((repo, os.getenv("GITHUB_SHA")), (bowl, PR)):
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cwd, text=True).strip()
            _require(head == expected, "CHECKOUT_PIN")
        _require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=bowl),
                 "DIRTY_POSTSEASON_CHECKOUT")
        for name, digest in PINS.items():
            _require(_sha(bowl / name) == digest, "PR_SOURCE_DRIFT:" + name)
        for name in ("scripts/generate_card_force.py", "data/model_selection/defaults_v1.json"):
            _require(_sha(repo / name) == PINS[name], "HOST_SOURCE_DRIFT:" + name)
        execute("capture", bowl, "-c", "import runpy,sys,pathlib; "
                "runpy.run_path(sys.argv[1])['_acquire'](pathlib.Path(sys.argv[2]))",
                Path(__file__).resolve(), source)
        frame = pd.read_parquet(source / "binary/cfb_current.parquet")
        raw, = frame[frame.game_id == 401932016].to_dict("records")
        _require(raw["home_id"] == 278 and raw["away_id"] == 6 and raw["neutral_site"] is True
                 and raw["completed"] is False and raw["start_time_tbd"] is False
                 and raw["season_type"] == "postseason" and raw["week"] == 1
                 and raw["home_division"] == raw["away_division"] == "fbs"
                 and pd.Timestamp(raw["start_date"]) == START, "BOWL_FIXTURE_CHANGED")
        execute("prepare", bowl, "scripts/prepare_cfb_current.py", "--source", source,
                "--output", packages, "--date", DAY)
        package_pin = _sha(package)
        pkg = _load(package)
        event, = pkg["events"]
        _require(pkg["captured_at_utc"] == pkg["training_cutoff_utc"] and pkg["forecast_date"] == DAY
                 and event["event_id"] == EVENT and event["provider_week"] == 1
                 and event["season_type"] == "postseason" and event["week"] > 1
                 and pkg["action_authority"] is False, "PACKAGE_SCOPE")
        _save(root / "producer.json", dict(package_sha256=package_pin, commit=PR,
                                          source_manifest_sha256=_sha(source / "manifest.json")))
        execute("verify", bowl, "scripts/verify_cfb_consumption.py", "--source", source,
                "--package", package, "--output", root / "verification.json")
        check = _load(root / "verification.json")
        _require(check["status"] == "PASS" and check["package_sha256"] == package_pin and
                 check["eligible_current_finals"] > 0, "CONSUMPTION_REPLAY")
        for name, operation in (("incumbent", incumbent), ("joint", joint)):
            try:
                _require(_sha(package) == package_pin, "PACKAGE_CHANGED")
                result["arms"][name] = operation()
            except Exception as exc:
                result["arms"][name] = dict(status="BLOCKED", reason=str(exc)[:400])
        ok = sum(s["status"] == "DIAGNOSTIC" for s in result["arms"].values())
        result["status"] = ("BLOCKED", "PARTIAL", "COMPLETED")[ok]
    except Exception as exc:
        result.update(status="BLOCKED", reason=str(exc)[:400])
    result["finished_utc"] = _now().isoformat()
    _save(root / "status.json", result)
    _save(root / "manifest.json", {str(p.relative_to(root)): _sha(p)
                                   for p in root.rglob("*") if p.is_file()})
    return result
