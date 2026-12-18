from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path
from typing import Any


class ChainStatus(Enum):
    VALID = "VALID"
    MISSING_RECORD = "MISSING_RECORD"
    DIGEST_MISMATCH = "DIGEST_MISMATCH"
    CHAIN_BREAK = "CHAIN_BREAK"
    OUT_OF_SEQUENCE = "OUT_OF_SEQUENCE"


@dataclass(frozen=True)
class RecordCheck:
    index: int
    record_id: str
    stored_digest: str
    computed_digest: str
    digest_match: bool
    previous_hash_match: bool
    status: ChainStatus
    reason: str | None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_json(obj: Any) -> str:
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def verify_registry(records: list[dict[str, Any]]) -> dict[str, Any]:
    checks = []
    issues = []
    expected_index = 0
    previous_hash = None

    for i, rec in enumerate(records):
        idx = rec.get("index")
        rec_id = rec.get("record_id", f"record_{i}")
        stored_digest = rec.get("digest", "")
        payload = rec.get("payload", {})
        stored_prev = rec.get("previous_hash")

        computed_digest = sha256_json(payload)
        digest_match = (computed_digest == stored_digest)

        prev_match = (stored_prev == previous_hash) if previous_hash is not None else True
        if i == 0:
            prev_match = (stored_prev is None or stored_prev == "")

        seq_ok = (idx == expected_index)
        expected_index += 1

        if not digest_match:
            status = ChainStatus.DIGEST_MISMATCH
            reason = "recomputed_digest_differs_from_stored"
        elif not prev_match:
            status = ChainStatus.CHAIN_BREAK
            reason = "previous_hash_does_not_link_to_prior_record"
        elif not seq_ok:
            status = ChainStatus.OUT_OF_SEQUENCE
            reason = f"index {idx} does not follow expected {expected_index - 1}"
        else:
            status = ChainStatus.VALID
            reason = None

        if status != ChainStatus.VALID:
            issues.append({
                "index": idx,
                "record_id": rec_id,
                "status": status.value,
                "reason": reason,
            })

        checks.append(RecordCheck(
            index=idx,
            record_id=rec_id,
            stored_digest=stored_digest,
            computed_digest=computed_digest,
            digest_match=digest_match,
            previous_hash_match=prev_match,
            status=status,
            reason=reason,
        ))
        previous_hash = stored_digest

    return {
        "total_records": len(checks),
        "valid": sum(1 for c in checks if c.status == ChainStatus.VALID),
        "issues": issues,
        "chain_intact": len(issues) == 0,
        "first_index": checks[0].index if checks else None,
        "last_index": checks[-1].index if checks else None,
        "checks": [
            {
                "index": c.index,
                "record_id": c.record_id,
                "status": c.status.value,
                "digest_match": c.digest_match,
                "previous_hash_match": c.previous_hash_match,
                "reason": c.reason,
            }
            for c in checks
        ],
    }


def verify_registry_file(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    data = json.loads(p.read_bytes())
    if isinstance(data, dict) and "records" in data:
        records = data["records"]
    elif isinstance(data, list):
        records = data
    else:
        raise ValueError("Unrecognized registry format: expected list or {records: [...]}")
    return verify_registry(records)


if __name__ == "__main__":
    import json as _json
    records = []
    prev = None
    for i in range(3):
        payload = {"event_id": f"CBB:{1000+i}", "forecast": f"f{i}"}
        digest = sha256_json(payload)
        records.append({
            "index": i,
            "record_id": f"rec_{i}",
            "digest": digest,
            "previous_hash": prev,
            "payload": payload,
        })
        prev = digest

    result = verify_registry(records)
    print(json.dumps({
        "total": result["total_records"],
        "valid": result["valid"],
        "chain_intact": result["chain_intact"],
        "issues": result["issues"],
    }, indent=2))