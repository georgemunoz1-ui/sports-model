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
    DUPLICATE_ID = "DUPLICATE_ID"
    EMPTY_REGISTRY = "EMPTY_REGISTRY"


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


def record_identity_digest(record: dict[str, Any]) -> str:
    identity = {
        "index": record.get("index"),
        "record_id": record.get("record_id"),
        "payload": record.get("payload", {}),
        "previous_hash": record.get("previous_hash"),
    }
    return sha256_json(identity)


def verify_registry(
    records: list[dict[str, Any]],
    expected_count: int | None = None,
    witnessed_head: str | None = None,
) -> dict[str, Any]:
    if not records:
        return {
            "total_records": 0,
            "valid": 0,
            "issues": [{"status": ChainStatus.EMPTY_REGISTRY.value, "reason": "registry_contains_no_records"}],
            "chain_intact": False,
            "empty_registry": True,
            "first_index": None,
            "last_index": None,
            "checks": [],
        }

    checks = []
    issues = []
    expected_index = 0
    previous_hash = None
    seen_ids = set()

    for i, rec in enumerate(records):
        idx = rec.get("index")
        rec_id = rec.get("record_id", f"record_{i}")
        stored_digest = rec.get("digest", "")
        payload = rec.get("payload", {})
        stored_prev = rec.get("previous_hash")

        if rec_id in seen_ids:
            issues.append({
                "index": idx,
                "record_id": rec_id,
                "status": ChainStatus.DUPLICATE_ID.value,
                "reason": "duplicate_record_id_in_registry",
            })
            previous_hash = stored_digest
            continue
        seen_ids.add(rec_id)

        computed_digest = record_identity_digest(rec)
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

    count_ok = True
    if expected_count is not None and len(records) != expected_count:
        count_ok = False
        issues.append({
            "index": None,
            "record_id": "registry",
            "status": ChainStatus.MISSING_RECORD.value,
            "reason": f"expected {expected_count} records, found {len(records)}",
        })

    head_ok = True
    if witnessed_head is not None and previous_hash != witnessed_head:
        head_ok = False
        issues.append({
            "index": None,
            "record_id": "chain_head",
            "status": ChainStatus.CHAIN_BREAK.value,
            "reason": f"chain head {previous_hash} does not match witnessed head {witnessed_head}",
        })

    chain_intact = len(issues) == 0 and count_ok and head_ok

    return {
        "total_records": len(checks),
        "valid": sum(1 for c in checks if c.status == ChainStatus.VALID),
        "issues": issues,
        "chain_intact": chain_intact,
        "empty_registry": False,
        "first_index": checks[0].index if checks else None,
        "last_index": checks[-1].index if checks else None,
        "expected_count": expected_count,
        "count_matches": count_ok,
        "witnessed_head": witnessed_head,
        "head_matches": head_ok,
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


def verify_registry_file(
    path: str | Path,
    expected_count: int | None = None,
    witnessed_head: str | None = None,
) -> dict[str, Any]:
    p = Path(path)
    data = json.loads(p.read_bytes())
    if isinstance(data, dict) and "records" in data:
        records = data["records"]
    elif isinstance(data, list):
        records = data
    else:
        raise ValueError("Unrecognized registry format: expected list or {records: [...]}")
    return verify_registry(records, expected_count=expected_count, witnessed_head=witnessed_head)


if __name__ == "__main__":
    import json as _json
    records = []
    prev = None
    for i in range(3):
        payload = {"event_id": f"CBB:{1000+i}", "forecast": f"f{i}"}
        identity = {
            "index": i,
            "record_id": f"rec_{i}",
            "payload": payload,
            "previous_hash": prev,
        }
        digest = sha256_json(identity)
        records.append({
            "index": i,
            "record_id": f"rec_{i}",
            "digest": digest,
            "previous_hash": prev,
            "payload": payload,
        })
        prev = digest

    result = verify_registry(records, expected_count=3, witnessed_head=prev)
    print(_json.dumps({
        "total": result["total_records"],
        "valid": result["valid"],
        "chain_intact": result["chain_intact"],
        "issues": result["issues"],
    }, indent=2))

    empty = verify_registry([], expected_count=3)
    print(_json.dumps({
        "empty": empty["empty_registry"],
        "chain_intact": empty["chain_intact"],
        "issues": empty["issues"],
    }, indent=2))