"""Held Dec 17 team-only previews. Never send outputs to the scheduled council.

Frozen NBA kernel/support adapter from 7de53deb965854205c1a00963c8abe154804e60e.
NHL independent preview from 0355aeef53f5282d1da0cd375995bd4fa548412c.
No production changes, selection, enrollment, wager or publication authority.
"""
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo


def main():
    if (os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.getenv("GITHUB_REPOSITORY") != "georgemunoz1-ui/sports-model"
            or dt.datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat() != "2026-12-17"):
        raise RuntimeError("HOSTED_DEC17_RESEARCH_ONLY")
    out = Path("out/teams")
    out.mkdir(parents=True, exist_ok=False)
    report = dict(action_authority=False, primary_eligible=False, shadow_only=True,
                  status="RED_HOLD", qualification="NO_PICK", official_units=0,
                  registration_eligible=False, registered_count=0, market_overlay=False,
                  run=os.environ["GITHUB_RUN_ID"], commit=os.environ["GITHUB_SHA"],
                  attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                  NFL="HOLD_NO_INDEPENDENT_CURRENT_WEEKLY_STATE_OR_DESIGNATION_PACKAGE")
    sys.path.insert(0, str(Path.cwd()))
    for league in ["NBA", "NHL"]:
        try:
            with TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
                if league == "NBA":
                    import card_nba
                    result = card_nba.run(tmp)
                    report[league] = dict(status=result["computation"], count=len(result["rows"]),
                                          role="Team history only, no availability effect")
                else:
                    import card_nhl
                    result = card_nhl.run(tmp)
                    report[league] = dict(status=result["status"], count=result["diagnostic_count"],
                                          role="Held preview only, no goalie confirmation binding")
                shutil.copytree(tmp, out / league)
        except Exception as exc:
            report[league] = dict(status="HOLD", reason=type(exc).__name__)
    report["finished_utc"] = dt.datetime.now(dt.UTC).isoformat()
    with (out / "status.json").open("x") as stream:
        json.dump(report, stream, indent=2)
    print(report)


if __name__ == "__main__":
    main()
