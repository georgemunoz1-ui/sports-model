"""Read-only December 13 cross-checks. Keep raw public pages outside model features."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen
from scripts.daily_card_workflow import validate_date

SOURCES = {
    "txst.com": ("401921421", 6655326),
    "meangreensports.com": ("401921421", 6655326),
    "lmulions.com": ("401917571", 6654111),
    "mcneesesports.com": ("401917571", 6654111),
}


def capture(output):
    validate_date("2026-12-13")
    output.mkdir(exist_ok=False)
    records = {}
    for domain, (eid, contest) in SOURCES.items():
        url = f"https://{domain}/sports/mens-basketball/schedule"
        record = {"url": url, "event_id": eid, "contest_id": contest}
        try:
            with urlopen(Request(url, headers={"User-Agent":"sports-model/research"}),timeout=20) as response:
                raw = response.read(8000001)
                record.update(final_url=response.url, status=response.status)
            record["retrieved"] = datetime.now(timezone.utc).isoformat()
            if response.url != url or response.status != 200 or len(raw)>8000000:
                raise ValueError("VENUE_PAGE_SOURCE")
            record["sha256"] = hashlib.sha256(raw).hexdigest()
            (output/(domain+".html")).write_bytes(raw)
        except (ValueError,OSError) as exc:
            record["error"] = str(exc)
        records[domain] = record
    (output/"sources.json").write_text(json.dumps(records,indent=2))


if __name__ == "__main__":
    capture(Path("official"))
