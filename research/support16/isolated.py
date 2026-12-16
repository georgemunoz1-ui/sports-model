"""Hosted research only. No registration or release."""
import os, importlib, json
from pathlib import Path
from datetime import datetime, timezone

def main():
    track = os.environ["TRACK"]
    if os.getenv("GITHUB_ACTIONS") != "true" or track not in ("nba","nhl","cbb","fbs"):
        raise RuntimeError("Invalid research scope")
    dest = Path(os.environ["RUNNER_TEMP"]) / "result"
    cutoff = datetime.fromisoformat("2026-12-16T17:00:00+00:00")
    def stamp():
        t = datetime.now(timezone.utc)
        if not cutoff.replace(hour=8) <= t < cutoff:
            raise RuntimeError("Outside pregame period")
        return t.isoformat()
    start = stamp()
    importlib.import_module("host_"+track).run(dest)
    from stress import write
    write(dest,track)
    if track=="nba":
        import paired_draws
        paired_draws.run(dest)
    if not any(x.is_file() for x in dest.rglob("*")):
        raise RuntimeError("No research output")
    (dest/"research_receipt.json").write_text(json.dumps(dict(
        track=track,started=start,finished=stamp(),revision=os.environ["GITHUB_SHA"],
        run=os.environ["GITHUB_RUN_ID"],attempt=os.environ["GITHUB_RUN_ATTEMPT"],
        action=False,registered=False,units=0,status="RED_HOLD"),indent=2))

if __name__ == "__main__":
    main()
