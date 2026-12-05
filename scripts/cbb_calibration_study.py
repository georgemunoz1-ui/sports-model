"""Issue native CBB research panels, grade their two quote cohorts and report the six-week study."""

import argparse
from datetime import date, datetime, timezone
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from models.common import discrete_research as D
from research import cbb_calibration_extension as study
from scripts import (
    capture_cbb_closing_benchmark as closes,
    score_frozen_cbb_closes as scorer,
)

BASE, EXT, sha = study.BASE, study.EXT, study.sha
NATIVE = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
INITIAL_SHA = "f52d6b8deb7e1051ce6434a3d39400644e30709a4c5454e277414c3fb7dc0361"


def protocol(day):
    for folder, expected in ((BASE, INITIAL_SHA), (EXT, study.PROTOCOL_SHA)):
        p = scorer.pinned(folder / "protocol.json", expected)
        if p["first_slate"] <= day <= p["last_slate"]:
            return p, expected
    raise ValueError("Date outside both fixed study windows")


def write(path, value):
    with path.open("x") as handle:
        json.dump(value, handle, sort_keys=True, separators=(",", ":"), allow_nan=False)
        handle.write("\n")


def native_run(checkout, name, *args, allow_review=False):
    expected = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=checkout, text=True
    ).strip()
    if (
        expected != NATIVE
        or subprocess.run(
            ["git", "diff", "--quiet", NATIVE, "--", "scripts"], cwd=checkout
        ).returncode
    ):
        raise ValueError("Native source differs from pinned workflow")
    rc = subprocess.run(
        [sys.executable, checkout / "scripts" / (name + ".py"), *map(str, args)],
        cwd=checkout,
    ).returncode
    if rc and not (allow_review and rc == 2):
        raise RuntimeError(f"{name} returned {rc}")


def seal(day, run, dest, existing_panel=None):
    p, proto_sha = protocol(day)
    dest.mkdir(parents=True, exist_ok=False)
    card = run / "forecast/card.json"
    if existing_panel:
        if (
            day != "2026-12-05"
            or sha(existing_panel)
            != "761b985f7047e37d9207201b82cbe64f5b8d9d560a04484f8edb558f18884aaa"
        ):
            raise ValueError("Only the original December 5 panel can be imported")
        shutil.copyfile(existing_panel, dest / "panel.json.gz")
    else:
        subprocess.run(
            [
                sys.executable,
                BASE / "freeze_native_panel.py",
                "--run",
                run,
                "--total-fit",
                BASE / "cbb_total_location_fit.json",
                "--output",
                dest / "panel.json.gz",
            ],
            check=True,
        )
    panel = scorer.pinned(dest / "panel.json.gz", sha(dest / "panel.json.gz"))
    ats = scorer.pinned(BASE / "frozen_ats_calibrator.json", p["ats"]["file_sha256"])
    total = scorer.pinned(
        BASE / "cbb_total_location_fit.json", panel["total_calibrator_sha256"]
    )
    games = scorer.validate_panel(panel, p, ats, total)
    if panel["date"] != day or sha(card) != panel["native_card_sha256"]:
        raise ValueError("Panel is detached from the issued native card")
    native_run(
        run / "native",
        "cbb_market_and_grades",
        "attach",
        "--card",
        card,
        "--card-sha",
        sha(card),
        "--inputs",
        run / "reconciliation",
        "--output",
        dest / "public-market.json",
    )
    market = json.loads((dest / "public-market.json").read_bytes())
    offers = study.public_offers(panel, market)
    events = [
        dict(
            event_id=r["event_id"],
            home=r["home_team"],
            away=r["away_team"],
            start_time_utc=r["start_time_utc"],
        )
        for r in games.values()
    ]
    write(
        dest / "board.json",
        dict(
            schema="sports.cbb_holdout_close_scope.v1",
            date=day,
            panel_sha256=sha(dest / "panel.json.gz"),
            events=events,
        ),
    )
    (dest / "card.json.gz").write_bytes(gzip.compress(card.read_bytes(), mtime=0))
    written = D.writer_clock()
    if any(
        D.stamp(written)
        >= min(D.stamp(g["start_time_utc"]), D.stamp(g["pregame_cutoff_utc"]))
        for g in games.values()
    ):
        raise ValueError("Receipt missed pregame deadline")
    write(
        dest / "pregame.json",
        dict(
            schema="sports.cbb_study_pregame.v1",
            date=day,
            protocol_sha256=proto_sha,
            written_at_utc=written,
            action_authority=False,
            scheduled=panel["scheduled"],
            eligible=len(games),
            public_pretip_spreads=len(offers),
            native_commit=NATIVE,
            files={
                name: sha(dest / name)
                for name in (
                    "card.json.gz",
                    "panel.json.gz",
                    "board.json",
                    "public-market.json",
                )
            },
        ),
    )


def empty_census(recon, day):
    covpath, mpath = recon / "coverage.json", recon / "manifest.json"
    cov, manifest = [json.loads(p.read_bytes()) for p in (covpath, mpath)]
    if (
        cov.get("status") != "RECONCILED"
        or cov["espn_events"]
        or cov["ncaa_events"]
        or cov["events"]
        or cov["issues"]
        or cov["unmatched_ncaa"]
    ):
        return None
    key = date.fromisoformat(day).strftime("%Y%m%d")
    if (
        manifest["coverage_sha256"] != sha(covpath)
        or manifest["date"] != key
        or manifest["failures"]
    ):
        raise ValueError("Empty census manifest mismatch")
    urls = set()
    for r in manifest["sources"]:
        file = (recon / r["file"]).resolve()
        if (
            file.parent != (recon / "raw").resolve()
            or sha(file) != r["sha256"]
            or r["url"] in urls
        ):
            raise ValueError("Repeated, missing or invalid empty census source")
        urls.add(r["url"])
    espn = [
        u
        for u in urls
        if u.startswith(
            "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard?"
        )
    ]
    ncaa = [u for u in urls if u.startswith("https://sdataprod.ncaa.com/")]
    if len(espn) != 3 or len(ncaa) != 2:
        raise ValueError("Missing independent daily schedule sources")
    return dict(
        date=day,
        espn_events=0,
        ncaa_events=0,
        manifest_sha256=sha(mpath),
        coverage_sha256=sha(covpath),
        sources=[dict(url=r["url"], sha256=r["sha256"]) for r in manifest["sources"]],
    )


def issue(day, checkout, work, dest):
    protocol(day)
    work.mkdir(parents=True, exist_ok=False)
    (work / "native").symlink_to(checkout, target_is_directory=True)
    recon, inputs, out = (
        work / "reconciliation",
        work / "model-inputs",
        work / "forecast",
    )
    native_run(
        checkout,
        "capture_cbb_daily",
        "--date",
        day,
        "--output",
        recon,
        allow_review=True,
    )
    if json.loads((recon / "coverage.json").read_bytes())["status"] == "BLOCKED":
        raise ValueError("Native schedule disagreement; pregame issuance blocked")
    empty = empty_census(recon, day)
    if empty:
        dest.mkdir(parents=True, exist_ok=False)
        shutil.copytree(recon, dest / "reconciliation")
        p, digest = protocol(day)
        write(
            dest / "pregame.json",
            dict(
                schema="sports.cbb_empty_study_day.v1",
                date=day,
                protocol_sha256=digest,
                action_authority=False,
                evidence=empty,
                written_at_utc=D.writer_clock(),
            ),
        )
        return
    native_run(checkout, "cbb_shadow", "capture", "--date", day, "--inputs", inputs)
    native_run(
        checkout,
        "cbb_shadow",
        "card",
        "--date",
        day,
        "--inputs",
        inputs,
        "--output",
        out,
        "--reconciliation-inputs",
        recon,
        "--reconciliation-manifest-sha256",
        sha(recon / "manifest.json"),
    )
    native_run(
        checkout,
        "verify_cbb_shadow",
        "--inputs",
        inputs,
        "--run",
        out,
        "--card-sha256",
        sha(out / "card.json"),
        "--reconciliation-inputs",
        recon,
        "--out",
        work / "verification.json",
    )
    seal(day, work, dest)


def grade(source, pre_sha, checkout, work, opening):
    pre = scorer.pinned(source / "pregame.json", pre_sha)
    day = pre["date"]
    p, proto_sha = protocol(day)
    if pre["schema"] == "sports.cbb_empty_study_day.v1":
        if (
            pre["protocol_sha256"] != proto_sha
            or pre["action_authority"] is not False
            or pre["evidence"] != empty_census(source / "reconciliation", day)
        ):
            raise ValueError("Invalid empty pregame census")
        if (
            opening
            or datetime.now(timezone.utc).astimezone(scorer.PACIFIC).date().isoformat()
            <= day
        ):
            raise ValueError(
                "An empty slate requires an independent after-date recheck"
            )
        work.mkdir(parents=True, exist_ok=False)
        recon = work / "postgame"
        native_run(
            checkout,
            "capture_cbb_daily",
            "--date",
            day,
            "--output",
            recon,
            allow_review=True,
        )
        confirmed = empty_census(recon, day)
        if not confirmed:
            raise ValueError("Previously empty slate changed or cannot be verified")
        write(
            work / "study-day.json",
            dict(
                schema="sports.cbb_verified_empty_study_day.v1",
                date=day,
                protocol_sha256=proto_sha,
                action_authority=False,
                eligible_ids=[],
                pregame_sha256=pre_sha,
                pregame_census=pre["evidence"],
                postgame_census=confirmed,
                written_at_utc=D.writer_clock(),
            ),
        )
        return
    files = pre["files"]
    if (
        pre["schema"] != "sports.cbb_study_pregame.v1"
        or pre["action_authority"] is not False
        or pre["protocol_sha256"] != proto_sha
        or pre["native_commit"] != NATIVE
        or set(files)
        != {"card.json.gz", "panel.json.gz", "board.json", "public-market.json"}
        or any(sha(source / k) != v for k, v in files.items())
    ):
        raise ValueError("Pregame receipt or bundle mismatch")
    work.mkdir(parents=True, exist_ok=False)
    panel = scorer.pinned(source / "panel.json.gz", files["panel.json.gz"])
    board = scorer.pinned(source / "board.json", files["board.json"])
    market = scorer.pinned(source / "public-market.json", files["public-market.json"])
    if board["panel_sha256"] != files["panel.json.gz"] or board["date"] != day:
        raise ValueError("Scope must match the frozen panel")
    card = work / "card.json"
    card.write_bytes(gzip.decompress((source / "card.json.gz").read_bytes()))
    if sha(card) != panel["native_card_sha256"]:
        raise ValueError("Archived native card mismatch")
    official = None
    if not opening:
        recon = work / "postgame"
        native_run(
            checkout,
            "capture_cbb_daily",
            "--date",
            day,
            "--output",
            recon,
            allow_review=True,
        )
        native_run(
            checkout,
            "cbb_market_and_grades",
            "grade",
            "--card",
            card,
            "--card-sha",
            sha(card),
            "--inputs",
            recon,
            "--manifest-sha",
            sha(recon / "manifest.json"),
            "--market",
            source / "public-market.json",
            "--market-sha",
            files["public-market.json"],
            "--output",
            work / "finals.json",
            allow_review=True,
        )
        official = json.loads((work / "finals.json").read_bytes())
    closes.capture(source / "board.json", work / "closing")
    capture_sha = sha(work / "closing/benchmark.json")
    capture = closes.verify_capture(
        source / "board.json", work / "closing", expected_sha256=capture_sha
    )
    ats = scorer.pinned(BASE / "frozen_ats_calibrator.json", p["ats"]["file_sha256"])
    total = scorer.pinned(
        BASE / "cbb_total_location_fit.json", panel["total_calibrator_sha256"]
    )
    grade = scorer.score(panel, p, ats, total, board, capture, official)
    grade["input_sha256"] = dict(
        protocol=proto_sha,
        panel=files["panel.json.gz"],
        close_board=files["board.json"],
        close_capture=capture_sha,
        ats_model=p["ats"]["file_sha256"],
        total_model=panel["total_calibrator_sha256"],
        finals=sha(work / "finals.json") if official else None,
    )
    grade["created_at_utc"] = D.writer_clock()
    write(work / "grade.json", grade)
    public = study.supplement(panel, market, official, grade, ats)
    write(
        work / "study-day.json",
        dict(
            schema="sports.cbb_extended_day.v1",
            date=day,
            action_authority=False,
            written_at_utc=D.writer_clock(),
            pregame_sha256=pre_sha,
            market_sha256=files["public-market.json"],
            eligible_ids=sorted(
                r["event_id"]
                for r in panel["rows"]
                if r["status"] == "FORECAST_GENERATED"
            ),
            grade=grade,
            public=public,
        ),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("issue")
    for arg in ("native", "work", "out"):
        a.add_argument("--" + arg, type=Path, required=True)
    a.add_argument("--date", type=date.fromisoformat, required=True)
    a = sub.add_parser("grade")
    for arg in ("pregame", "native", "out"):
        a.add_argument("--" + arg, type=Path, required=True)
    a.add_argument("--pregame-sha256", required=True)
    a.add_argument("--opening", action="store_true")
    a = sub.add_parser("summarize")
    a.add_argument("receipts", type=Path, nargs="*")
    a.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.command == "issue":
        issue(
            args.date.isoformat(),
            args.native.resolve(),
            args.work.resolve(),
            args.out.resolve(),
        )
    elif args.command == "grade":
        grade(
            args.pregame.resolve(),
            args.pregame_sha256,
            args.native.resolve(),
            args.out.resolve(),
            args.opening,
        )
    else:
        write(
            args.out,
            study.summarize([json.loads(f.read_bytes()) for f in args.receipts]),
        )


if __name__ == "__main__":
    main()
