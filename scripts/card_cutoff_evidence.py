"""Read independent cutoff-quote attestations; the forecast stage cannot approve itself."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from models.common import discrete_research as D


# Empty until independent source review accepts an immutable H2 batch. A stage,
# environment flag, match on retrieval time, or a passing PR cannot enroll it.
REVIEWED_RECEIPTS = frozenset()
RECEIPT_PATH = "quote-evidence/cutoff-attestation.json"


@lru_cache(maxsize=4)
def _claims(raw, expected):
    if sha256(raw).hexdigest() != expected:
        return frozenset()
    data = json.loads(raw)
    if data["schema"] != "sports.reviewed_cutoff_quotes.v1":
        return frozenset()
    return frozenset((r["event_id"], r["parent_row_sha256"], r["cutoff_utc"],
                      r["snapshot_sha256"], r["source_sha256"], r["source_file"])
                     for r in data["verified_contracts"])


def admitted_snapshots(root, hashes, event, parent_sha, cutoff, contracts):
    """Only independently attested exact snapshots with their raw source bytes."""
    pin = hashes.get(RECEIPT_PATH)
    if not pin or pin not in REVIEWED_RECEIPTS:
        return set()
    root = Path(root).resolve()

    def read(rel):
        name = Path(rel)
        path = (root / name).resolve()
        if name.is_absolute() or not path.is_relative_to(root) or rel not in hashes:
            raise ValueError("UNBOUND_QUOTE_EVIDENCE")
        return path.read_bytes()

    try:
        claims = _claims(read(RECEIPT_PATH), pin)
    except (OSError, ValueError, TypeError, KeyError):
        return set()
    wanted = {D.digest(c["snapshot"]): c["snapshot"].get("source_sha256") for c in contracts}
    admitted = set()
    for eid, parent, instant, snapshot, source, rel in claims:
        if ((eid, parent, instant) != (event, parent_sha, cutoff) or snapshot not in wanted
                or source != wanted[snapshot] or hashes.get(rel) != source):
            continue
        try:
            if sha256(read(rel)).hexdigest() == source:
                admitted.add(snapshot)
        except (OSError, ValueError):
            continue
    return admitted
