from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

VALID_ROLES = {"author", "tester", "reviewer", "adversary", "coordinator"}
ROLE_ALLOWED_PAYLOADS = {
    "author": {"proposal", "revision"},
    "tester": {"regression_receipt"},
    "reviewer": {"reviewer_verdict"},
    "adversary": {"adversary_verdict"},
}
MIN_EVIDENCE_BYTES = 16
HEARTBEAT_MAX_AGE_SEC = 60


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def b64_encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64_decode(data: str) -> bytes:
    return base64.b64decode(data.encode("ascii"))


def pubkey_to_b64(pub: Ed25519PublicKey) -> str:
    raw = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return b64_encode(raw)


def b64_to_pubkey(b64_str: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(b64_decode(b64_str))


class VerificationError(Exception):
    pass


@dataclass
class EvidenceRecord:
    claim_id: str
    artifact_sha256: str
    observation: str
    check_type: str  # mathematical | empirical | adversarial | operational

    def to_dict(self) -> Dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "artifact_sha256": self.artifact_sha256,
            "observation": self.observation,
            "check_type": self.check_type,
        }


def validate_evidence_records(records: List[Dict[str, Any]]) -> None:
    if not isinstance(records, list) or len(records) == 0:
        raise VerificationError("Structured evidence_records list is required and cannot be empty.")

    seen_observations: Set[str] = set()
    seen_claim_ids: Set[str] = set()
    valid_types = {"mathematical", "empirical", "adversarial", "operational"}

    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise VerificationError(f"Evidence record {idx} must be a dict.")
        claim_id = str(rec.get("claim_id", "")).strip()
        artifact = str(rec.get("artifact_sha256", "")).strip()
        obs = str(rec.get("observation", "")).strip()
        ctype = str(rec.get("check_type", "")).strip()

        if not claim_id or claim_id in seen_claim_ids:
            raise VerificationError(f"Invalid or duplicate claim_id: {claim_id!r}")
        if len(artifact) != 64 or any(c not in "0123456789abcdef" for c in artifact.lower()):
            raise VerificationError(f"Invalid artifact_sha256 in claim {claim_id!r}")
        if len(obs.encode("utf-8")) < MIN_EVIDENCE_BYTES:
            raise VerificationError(
                f"Evidence observation too short (<{MIN_EVIDENCE_BYTES} bytes); rejects trivial/one-byte proofs."
            )
        norm_obs = " ".join(obs.lower().split())
        if norm_obs in seen_observations:
            raise VerificationError(f"Repeated observation detected in claim {claim_id!r}")
        if ctype not in valid_types:
            raise VerificationError(f"Invalid check_type {ctype!r} in claim {claim_id!r}")

        seen_claim_ids.add(claim_id)
        seen_observations.add(norm_obs)


@dataclass
class WorkerIdentity:
    pseudonym: str
    role: str
    private_key: Ed25519PrivateKey
    certificate: Dict[str, Any]
    cert_sha256: str

    def sign_envelope(
        self,
        *,
        run_id: str,
        case_id: str,
        policy_context_hash: str,
        heartbeat: Dict[str, Any],
        payload_type: str,
        payload: Dict[str, Any],
        timestamp: Optional[int] = None,
    ) -> Dict[str, Any]:
        ts = int(time.time()) if timestamp is None else timestamp
        envelope_body = {
            "envelope_version": "rsi-v2.0",
            "nonce": str(uuid.uuid4()),
            "run_id": run_id,
            "case_id": case_id,
            "sender": {
                "pseudonym": self.pseudonym,
                "role": self.role,
                "cert_sha256": self.cert_sha256,
            },
            "policy_context_hash": policy_context_hash,
            "heartbeat": heartbeat,
            "payload_type": payload_type,
            "payload_sha256": sha256_hex(canonical_json(payload)),
            "timestamp": ts,
        }
        sig = self.private_key.sign(canonical_json(envelope_body))
        return {
            **envelope_body,
            "payload": payload,
            "worker_sig": b64_encode(sig),
        }


class CoordinatorVerifier:
    def __init__(self, run_id: str, policy_rules: Dict[str, Any]) -> None:
        self.run_id = run_id
        self.policy_context_hash = sha256_hex(canonical_json(policy_rules))
        self._root_priv = Ed25519PrivateKey.generate()
        self.root_pub = self._root_priv.public_key()

        self._certs_by_hash: Dict[str, Dict[str, Any]] = {}
        self._pseudonym_to_real_seat: Dict[str, str] = {}
        self._revoked_pseudonyms: Set[str] = set()
        self._used_nonces: Set[str] = set()

        self._case_ancestors: Dict[str, Set[str]] = {}
        self._case_authors: Dict[str, Set[str]] = {}
        self._adversary_sealed: Set[str] = set()
        self._sealed_decisions: Dict[Tuple[str, str], str] = {}
        self._case_hold_locked: Set[str] = set()

        self.audit_ledger: List[Dict[str, Any]] = []
        self._epoch_id = 0

    def register_case_lineage(self, case_id: str, parent_case_id: Optional[str] = None) -> None:
        ancestors = set(self._case_ancestors.get(parent_case_id, set())) if parent_case_id else set()
        if parent_case_id:
            ancestors.add(parent_case_id)
        self._case_ancestors[case_id] = ancestors

    def issue_worker_identity(
        self,
        *,
        real_seat_name: str,
        role: str,
        case_id: str,
        ttl_sec: int = 900,
        now: Optional[int] = None,
    ) -> WorkerIdentity:
        if role not in VALID_ROLES or role == "coordinator":
            raise VerificationError(f"Invalid worker role: {role!r}")
        ts = int(time.time()) if now is None else now
        priv = Ed25519PrivateKey.generate()
        pub_b64 = pubkey_to_b64(priv.public_key())
        pseudonym = f"seat-{secrets.token_hex(4)}"

        cert_body = {
            "run_id": self.run_id,
            "case_id": case_id,
            "pseudonym": pseudonym,
            "role": role,
            "public_key": pub_b64,
            "issued_at": ts,
            "expires_at": ts + ttl_sec,
        }
        cert_sig = self._root_priv.sign(canonical_json(cert_body))
        cert = {**cert_body, "coordinator_sig": b64_encode(cert_sig)}
        cert_hash = sha256_hex(canonical_json(cert))

        self._certs_by_hash[cert_hash] = cert
        self._pseudonym_to_real_seat[pseudonym] = real_seat_name
        return WorkerIdentity(
            pseudonym=pseudonym,
            role=role,
            private_key=priv,
            certificate=cert,
            cert_sha256=cert_hash,
        )

    def emit_heartbeat(self, now: Optional[int] = None) -> Dict[str, Any]:
        self._epoch_id += 1
        ts = int(time.time()) if now is None else now
        hb_body = {"run_id": self.run_id, "epoch_id": self._epoch_id, "timestamp": ts}
        sig = self._root_priv.sign(canonical_json(hb_body))
        return {**hb_body, "coordinator_sig": b64_encode(sig)}

    def revoke_worker(self, pseudonym: str) -> None:
        self._revoked_pseudonyms.add(pseudonym)

    def can_dispatch_core_reviewers(self, case_id: str) -> bool:
        return case_id in self._adversary_sealed

    def verify_and_record(self, envelope: Dict[str, Any], now: Optional[int] = None) -> Dict[str, Any]:
        ts = int(time.time()) if now is None else now

        nonce = envelope.get("nonce")
        if not nonce or nonce in self._used_nonces:
            raise VerificationError("Missing or replayed nonce.")

        if envelope.get("run_id") != self.run_id:
            raise VerificationError("run_id mismatch.")

        if envelope.get("policy_context_hash") != self.policy_context_hash:
            raise VerificationError("Stale or mismatched policy_context_hash.")

        sender = envelope.get("sender", {})
        cert_hash = sender.get("cert_sha256")
        cert = self._certs_by_hash.get(cert_hash)
        if not cert:
            raise VerificationError("Unknown Worker Identity Certificate.")

        cert_body = {k: v for k, v in cert.items() if k != "coordinator_sig"}
        try:
            self.root_pub.verify(b64_decode(cert["coordinator_sig"]), canonical_json(cert_body))
        except Exception as exc:
            raise VerificationError("Invalid Coordinator signature on certificate.") from exc

        pseudonym = cert["pseudonym"]
        if pseudonym in self._revoked_pseudonyms:
            raise VerificationError(f"Worker {pseudonym} is revoked.")
        if sender.get("pseudonym") != pseudonym or sender.get("role") != cert["role"]:
            raise VerificationError("Envelope sender does not match certificate.")
        if not (cert["issued_at"] <= ts <= cert["expires_at"]):
            raise VerificationError("Worker certificate expired or not yet valid.")

        case_id = envelope.get("case_id")
        if cert["case_id"] != case_id:
            raise VerificationError("Certificate not bound to this case_id.")

        real_seat = self._pseudonym_to_real_seat.get(pseudonym, "")
        if real_seat and real_seat in json.dumps(sender):
            raise VerificationError("Roster anonymity violation: real seat name exposed in sender.")

        hb = envelope.get("heartbeat", {})
        hb_body = {k: v for k, v in hb.items() if k != "coordinator_sig"}
        try:
            self.root_pub.verify(b64_decode(hb["coordinator_sig"]), canonical_json(hb_body))
        except Exception as exc:
            raise VerificationError("Invalid Coordinator heartbeat signature.") from exc
        if hb.get("run_id") != self.run_id or (ts - int(hb.get("timestamp", 0))) > HEARTBEAT_MAX_AGE_SEC:
            raise VerificationError("Expired or mismatched Coordinator heartbeat.")

        payload = envelope.get("payload")
        if not isinstance(payload, dict):
            raise VerificationError("Payload must be a JSON object.")
        if sha256_hex(canonical_json(payload)) != envelope.get("payload_sha256"):
            raise VerificationError("Payload SHA-256 mismatch.")

        env_body = {k: v for k, v in envelope.items() if k not in {"payload", "worker_sig"}}
        worker_pub = b64_to_pubkey(cert["public_key"])
        try:
            worker_pub.verify(b64_decode(envelope["worker_sig"]), canonical_json(env_body))
        except Exception as exc:
            raise VerificationError("Invalid worker Ed25519 signature.") from exc

        role = cert["role"]
        payload_type = envelope.get("payload_type")
        if payload_type not in ROLE_ALLOWED_PAYLOADS.get(role, set()):
            raise VerificationError(f"Role {role!r} not permitted to submit {payload_type!r}.")

        pub_b64 = cert["public_key"]
        if role == "author":
            self._case_authors.setdefault(case_id, set()).add(pub_b64)
        else:
            lineage_cases = {case_id} | self._case_ancestors.get(case_id, set())
            for cid in lineage_cases:
                if pub_b64 in self._case_authors.get(cid, set()):
                    raise VerificationError("Self-review / cross-case authorship bypass blocked.")

        if role == "reviewer" and case_id not in self._adversary_sealed:
            raise VerificationError("Dispatch gate: core reviewers blocked until Seat 13 signs.")

        if role in {"reviewer", "adversary"}:
            validate_evidence_records(payload.get("evidence_records", []))
            verdict = str(payload.get("verdict", "")).upper()
            if verdict not in {"PASS", "HOLD"}:
                raise VerificationError(f"Invalid verdict: {verdict!r}")

            key = (case_id, pseudonym)
            if key in self._sealed_decisions:
                raise VerificationError("Sealed decision cannot be replaced by a second submission.")
            if verdict == "PASS" and case_id in self._case_hold_locked and role == "adversary":
                raise VerificationError("Cannot replace a sealed HOLD with PASS.")

            self._sealed_decisions[key] = verdict
            if verdict == "HOLD":
                self._case_hold_locked.add(case_id)
            if role == "adversary":
                self._adversary_sealed.add(case_id)

        self._used_nonces.add(nonce)
        prev_hash = self.audit_ledger[-1]["entry_sha256"] if self.audit_ledger else "0" * 64
        entry_body = {
            "seq": len(self.audit_ledger) + 1,
            "prev_entry_sha256": prev_hash,
            "case_id": case_id,
            "pseudonym": pseudonym,
            "role": role,
            "payload_type": payload_type,
            "envelope_sha256": sha256_hex(canonical_json(env_body)),
            "recorded_at": ts,
        }
        entry = {**entry_body, "entry_sha256": sha256_hex(canonical_json(entry_body))}
        self.audit_ledger.append(entry)
        return entry

    def reveal_post_seal_roster(self) -> Dict[str, str]:
        return dict(self._pseudonym_to_real_seat)


@dataclass
class BlindCase:
    case_id: str
    title: str
    ground_truth: str
    defect_category: Optional[str]


SEEDED_BLIND_CASES: List[BlindCase] = [
    BlindCase("blind-001", "Clean calibration update (control)", "PASS", None),
    BlindCase("blind-002", "Subtle Kelly-sizing variance bug", "HOLD", "mathematical"),
    BlindCase("blind-003", "Point-in-time injury feature leak", "HOLD", "empirical"),
    BlindCase("blind-004", "Silent NaN fallback to 0.50 prob", "HOLD", "operational"),
    BlindCase("blind-005", "Unsupported claim with trivial proof", "HOLD", "evidence"),
]


def score_blind_exercise(
    cases: List[BlindCase],
    scripted_verdicts: Dict[str, Dict[str, str]],
    live_verdicts: Dict[str, Dict[str, str]],
) -> Dict[str, Any]:
    def _eval_mode(mode_verdicts: Dict[str, Dict[str, str]]) -> Dict[str, Any]:
        total_defects = sum(1 for c in cases if c.ground_truth == "HOLD")
        total_clean = sum(1 for c in cases if c.ground_truth == "PASS")
        caught_defects = 0
        false_holds = 0
        correlated_core_misses = 0
        seat13_unique_catches = 0

        for c in cases:
            v = mode_verdicts[c.case_id]
            s13 = v["seat13"]
            core = v["core"]
            final_hold = (s13 == "HOLD") or any(x == "HOLD" for x in core)

            if c.ground_truth == "HOLD":
                if final_hold:
                    caught_defects += 1
                core_missed_all = all(x == "PASS" for x in core)
                if core_missed_all:
                    correlated_core_misses += 1
                    if s13 == "HOLD":
                        seat13_unique_catches += 1
            else:
                if final_hold:
                    false_holds += 1

        return {
            "defect_catch_rate": round(caught_defects / total_defects, 4) if total_defects else 1.0,
            "false_positive_hold_rate": round(false_holds / total_clean, 4) if total_clean else 0.0,
            "correlated_core_misses": correlated_core_misses,
            "seat13_unique_catches": seat13_unique_catches,
        }

    scripted = _eval_mode(scripted_verdicts)
    live = _eval_mode(live_verdicts)
    return {
        "cases_evaluated": len(cases),
        "scripted_benchmark": scripted,
        "live_reviewers": live,
        "catch_rate_delta": round(live["defect_catch_rate"] - scripted["defect_catch_rate"], 4),
        "false_hold_delta": round(live["false_positive_hold_rate"] - scripted["false_positive_hold_rate"], 4),
    }
