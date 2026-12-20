"""Bounded public capability check. A ticker date is not an official kickoff."""
from datetime import date,datetime,timezone
import json
from pathlib import Path
import sys
from time import sleep
from .kalshi_depth import probe,SERIES


def census(day):
    tag = date.fromisoformat(day).strftime("%y%b%d").upper()
    rows = []
    for series in sorted(SERIES):
        result = probe(series=series,day_code=tag)
        rows.append(result)
        if result["reason"] in {"HTTP_429","HTTP_401","HTTP_403"}:
            break
        sleep(.35)
    return dict(target_date_code=tag,series_checked=len(rows),series_requested=len(SERIES),
                sample="First matching active binary ticker per series on first page. CFB division unknown.",
                observed_pairs=sum(r["two_sided"] for r in rows),results=rows,
                verified_pregame_contracts=0,official_units=0,market_overlay=False,action_authority=False)


if __name__=="__main__":
    if datetime.now(timezone.utc).date() > date(2026,12,21):
        raise SystemExit("Probe window closed")
    with Path(sys.argv[1]).open("x") as f:
        summary=census("2026-12-21")
        json.dump(summary,f,sort_keys=True,allow_nan=False)
    print("KALSHI_SCOPE",summary["series_checked"],summary["observed_pairs"])
