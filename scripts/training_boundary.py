"""Keep retrospective training captures out of prospective registration.

The digest binds the label and body for integrity. It is not a signature or
proof of observation time. Native provenance and clock checks still apply.
"""
import hashlib
import hmac
import json
from pathlib import Path
from urllib.parse import unquote

SCHEMA = "sports.training_capture.v1"
LANE = "TRAINING_ONLY"


def _packed(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def make_training_receipt(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("TRAINING_PAYLOAD_REQUIRED")
    body = {"schema": SCHEMA, "lane": LANE, "payload": payload}
    raw = _packed(body)
    return {**json.loads(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def verify_training_receipt(receipt: dict) -> dict:
    if (not isinstance(receipt, dict) or set(receipt) != {"schema", "lane", "payload", "sha256"}
            or receipt["schema"] != SCHEMA or receipt["lane"] != LANE):
        raise ValueError("TRAINING_RECEIPT_LABEL_OR_SCHEMA")
    expected = make_training_receipt(receipt["payload"])
    digest = receipt["sha256"]
    if not isinstance(digest, str) or not digest.isascii() or not hmac.compare_digest(digest, expected["sha256"]):
        raise ValueError("TRAINING_RECEIPT_HASH")
    return expected["payload"]


def _path_policy(text, *, local):
    parts = Path(unquote(text).replace("\\", "/").casefold()).parts
    if ("data", "training") in zip(parts, parts[1:]):
        raise ValueError("TRAINING_ONLY_PATH")
    if local and ".." in parts:
        raise ValueError("REGISTRATION_PATH_TRAVERSAL")


def forward_path(path):
    """Reject forbidden lexical paths before any read, even if a link points out."""
    path = Path(path)
    _path_policy(str(path.absolute()), local=True)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("REGISTRATION_SYMLINK")
    _path_policy(str(path.resolve()), local=True)
    return path


def forward_record(value, *, base=None):
    """Inspect nested provenance, including copied captures and local receipt references."""
    if isinstance(value, dict):
        if value.get("schema") in (SCHEMA, "training.scoreboards.v1", "nba-training-v1") or value.get("lane") == LANE:
            verify_training_receipt(value)
            raise ValueError("TRAINING_ONLY_RECEIPT")
        if isinstance(value.get("payload"), dict) and "sha256" in value:
            # Even removal of both marker fields cannot reuse the training digest.
            if value["sha256"] == make_training_receipt(value["payload"])["sha256"]:
                raise ValueError("TRAINING_RECEIPT_LABEL_OR_SCHEMA")
        for key, item in value.items():
            if isinstance(key, str):
                _path_policy(key, local=False)
            if isinstance(item, str) and base is not None and key in (
                    "path", "file", "source", "source_path", "capture_path", "receipt_path", "receipt"):
                if "://" not in item and (key.endswith("_path") or "/" in item or item.endswith((".json", ".receipt"))):
                    ref = forward_path(Path(base) / item)
                    if not ref.resolve().is_relative_to(Path(base).resolve()):
                        raise ValueError("REGISTRATION_REFERENCE_ESCAPE")
                    if ref.is_file():
                        check_file(ref)
                    elif key == "receipt_path":
                        raise ValueError("REGISTRATION_RECEIPT_MISSING")
            forward_record(item, base=base)
    elif isinstance(value, (list, tuple)):
        for item in value:
            forward_record(item, base=base)
    elif isinstance(value, str):
        if value.strip().upper() == LANE or value == SCHEMA:
            raise ValueError("TRAINING_ONLY_LABEL")
        _path_policy(value, local=False)


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("REGISTRATION_DUPLICATE_JSON_KEY")
        obj[key] = value
    return obj


def check_bytes(raw):
    """Inspect JSON regardless of filename. Non-JSON native sources remain opaque."""
    if raw.lstrip().startswith((b"{", b"[", b"\xef\xbb\xbf")) or raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            obj = json.loads(raw, object_pairs_hook=_unique)
        except (UnicodeDecodeError, json.JSONDecodeError):
            if LANE.encode() in raw or SCHEMA.encode() in raw:
                raise ValueError("TRAINING_ONLY_LABEL")
        else:
            forward_record(obj)


def sidecars(path):
    return {path.with_suffix(".receipt"), path.with_suffix(".receipt.json"),
            Path(str(path) + ".receipt"), Path(str(path) + ".receipt.json")}


def check_file(path, *, adjacent=True):
    path = forward_path(path)
    if adjacent:
        for sidecar in sidecars(path):
            if sidecar != path and forward_path(sidecar).is_file():
                check_file(sidecar, adjacent=False)
    with path.open("rb") as stream:
        if stream.read(1) not in (b"\x93", b"P"):  # NPY and ZIP/NPZ are checked by native validators.
            stream.seek(0)
            check_bytes(stream.read())


def forward_json(path, *, references=False):
    path = forward_path(path)
    for sidecar in sidecars(path):
        if sidecar != path and forward_path(sidecar).is_file():
            check_file(sidecar, adjacent=False)
    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    forward_record(obj, base=path.parent if references else None)
    return obj


def check_stage(stage):
    """Preflight paths before manifest verification can hash a forbidden input."""
    stage = forward_path(stage)
    for path in stage.rglob("*"):
        forward_path(path)
        if path.is_file() and path.suffix.lower() in (".json", ".receipt"):
            check_file(path, adjacent=False)
