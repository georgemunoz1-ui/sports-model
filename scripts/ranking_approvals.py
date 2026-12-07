"""Detached, principal-bound reviews over immutable bytes. Research authority remains OFF."""
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from scripts.card_admission import AdmissionError, require

# No wagering reviewers have been enrolled. Keys can only be added by a reviewed code change.
TRUSTED_REVIEWERS = {}
DOMAIN = b"sports-model/wager-ranking/v1\x00"


def approval_statement(ranking):
    require(ranking["purpose"] == "WAGERING" and ranking.get("slate") and ranking.get("rankings"),
            "EXACT_WAGER_RANKING_REQUIRED")
    for key in ("input_sha256", "run_sha256", "model_sha256"):
        value = ranking.get(key, "")
        require(isinstance(value,str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value),
                "VERSIONED_RANKING_REQUIRED")
    return DOMAIN + hashlib.sha256(json.dumps(ranking, sort_keys=True, separators=(",",":"),
                                               allow_nan=False).encode()).digest()


def check_reviews(ranking, reviews):
    statement = approval_statement(ranking)
    valid = set()
    with TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "statement").write_bytes(statement)
        keys = set()
        for review in reviews:
            reviewer = review["reviewer"]
            public_key = TRUSTED_REVIEWERS.get(reviewer)
            require(public_key and reviewer not in valid, "UNENROLLED_OR_DUPLICATE_REVIEWER")
            keyfile = tmp / "public.pem"
            keyfile.write_bytes(public_key.encode())
            canonical = subprocess.run(["openssl","pkey","-pubin","-in",str(keyfile),"-outform","DER"],
                                       check=True,capture_output=True).stdout
            require(canonical not in keys, "DISTINCT_REVIEWER_KEYS_REQUIRED")
            signature = bytes.fromhex(review["signature_hex"])
            (tmp / "signature").write_bytes(signature)
            result = subprocess.run(["openssl","pkeyutl","-verify","-pubin","-inkey",str(keyfile),
                "-rawin","-in",str(tmp / "statement"),"-sigfile",str(tmp / "signature")], capture_output=True)
            require(result.returncode == 0, "UNVERIFIED_REVIEW_SIGNATURE")
            valid.add(reviewer)
            keys.add(canonical)
    require(len(valid) >= 2, "TWO_VERIFIED_REVIEWERS_REQUIRED")
    return sorted(valid)


def research_only(card):
    # No path through this function can issue a wager, even after two valid signatures.
    if (card.get("wagering_rankings") is not None or card.get("action_authority") is True
            or card.get("actionable") is True or card.get("official_units", 0) != 0):
        if card.get("wagering_rankings") is not None:
            check_reviews(card["wagering_rankings"], card.get("ranking_reviews", []))
        raise AdmissionError("WAGERING_AUTHORITY_OFF")
