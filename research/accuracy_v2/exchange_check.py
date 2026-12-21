"""Bounded public capability check. A ticker date is not an official kickoff."""
from datetime import date,datetime,timezone
import json
from pathlib import Path
import sys
from time import sleep
from .kalshi_depth import probe,SERIES


# Previously observed event suffixes from run 50696376937. These are search
# candidates only. No schedule/model identity or divisional equivalence implied.
TARGETS = {"KXNBASPREAD":"CHIMIA", "KXNBATOTAL":"CHIMIA","KXNCAAFSPREAD":"APPMTU",
           "KXNCAAFTOTAL":"APPMTU", "KXNCAAMBGAME":"BELILST","KXNFLSPREAD":"NEKC",
           "KXNFLTOTAL":"NEKC","KXNHLTOTAL":"CARVGK"}


def census(day, *, followup=False):
    tag = date.fromisoformat(day).strftime("%y%b%d").upper()
    rows = []
    series_set = TARGETS if followup else SERIES
    for series in sorted(series_set):
        event = series+"-"+tag+TARGETS[series] if followup else None
        result = probe(series=series,day_code=tag,event=event)
        rows.append(result)
        if result["reason"] in {"HTTP_429","HTTP_401","HTTP_403"}:
            break
        sleep(.35)
    return dict(target_date_code=tag,series_checked=len(rows),series_requested=len(series_set),targeted_followup=followup,
                sample="First matching active binary ticker per series on first page. CFB division unknown.",
                observed_pairs=sum(r["two_sided"] for r in rows),results=rows,
                verified_pregame_contracts=0,official_units=0,market_overlay=False,action_authority=False)


if __name__=="__main__":
    if datetime.now(timezone.utc).date() > date(2026,12,21):
        raise SystemExit("Probe window closed")
    with Path(sys.argv[1]).open("x") as f:
        summary=census("2026-12-21",followup="--followup" in sys.argv[2:])
        json.dump(summary,f,sort_keys=True,allow_nan=False)
    print("KALSHI_SCOPE",summary["series_checked"],summary["observed_pairs"])
