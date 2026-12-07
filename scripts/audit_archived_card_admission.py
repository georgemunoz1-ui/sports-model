"""Read an original downloaded daily-card ZIP and run the preflight against its native rows."""
import argparse
import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.card_admission import AdmissionError, input_gate
from scripts.card_summary_evidence import event_reviews


def audit(archive):
    with ZipFile(archive) as z, TemporaryDirectory() as tmp:
        cert = json.loads(z.read("manifest.json"))
        board = json.loads(z.read("board.json"))
        assert hashlib.sha256(z.read("board.json")).hexdigest() == cert["board.json"]
        checks = []
        for path in sorted(cert):
            parts = path.split("/")
            if len(parts) != 3 or parts[0] != "native" or parts[-1] == "forecast_review.json":
                continue
            league = parts[1]
            native = z.read(path)
            if hashlib.sha256(native).hexdigest() != cert[path]:
                raise ValueError("ARCHIVED_NATIVE_DIGEST")
            card = json.loads(native)
            review = f"native/{league}/forecast_review.json"
            if review in cert:
                data = z.read(review)
                if hashlib.sha256(data).hexdigest() != cert[review]:
                    raise ValueError("ARCHIVED_REVIEW_DIGEST")
                reviews = event_reviews(card, json.loads(data))
            else:
                reviews = {}
            ids = {g["event_id"] for g in board if g["league"] == league and g["verified_pregame"]}
            for row in card["forecasts"]:
                if row["event_id"] not in ids:
                    continue
                try:
                    input_gate(league, row, reviews.get(row["event_id"],{}), Path(tmp), True, cutoff=card["as_of_utc"], issued_utc=card["generated_at_utc"])
                    status = "NO_BLOCK_FROM_THIS_INPUT_GATE"
                except AdmissionError as e:
                    status = str(e)
                checks.append(dict(league=league,event=row["event_id"],model_id=row.get("model_id"),
                                status=status,native_file_sha256=cert[path]))
    blocked = [r for r in checks if r["status"] != "NO_BLOCK_FROM_THIS_INPUT_GATE"]
    return dict(archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
                status="BLOCKED" if blocked else "INPUT_GATE_CLEAR", evaluated=len(checks),
                blocked=len(blocked), produced_card_bytes=0, mode="READ_ONLY_PREFLIGHT", events=checks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    result = audit(args.archive)
    print(json.dumps(result,indent=2))
    sys.exit(2 if result["blocked"] else 0)
