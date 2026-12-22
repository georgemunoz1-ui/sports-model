"""Read back the first hosted paper run independently of scheduled deployment."""
from datetime import datetime
from hashlib import sha256
import json
from zipfile import ZipFile
from scripts.recovery_intake import check, read_pinned

ARTIFACT = "bea3fb3fc65d54e815a4d9c19c2ab2860853fbcbea263a6abdca343cff865ed8"
RECEIPT = "docs/releases/2026-12-21-recovery/nfl-paper-receipt.json"
PINS = {
    RECEIPT: "24e1fc69d144f7f3b713108305a4d389e461100267537dcd0489ad29b3ea9ec1",
    "scripts/rj006_seed.py": "08afd4bb1ef59bb0be2ce8038ba49c29a7496e8705ac60828e14b18d113abd29",
    "scripts/rj006_capture.py": "4e7565afaaba014634bcb77c5230dcff3bcc27201fe56a1ed053d6abe4c48412",
    ".github/workflows/rj006-paper.yml": "934eb5c240c5fdf85d6c3081bdffd04575ee1a22f79e4c8b7136ac61f3508b91",
}


def verify(root, archive=None):
    r = read_pinned(root/RECEIPT, PINS[RECEIPT])
    pins = {**PINS, "scripts/rj006_paper.py": r["policy_sha256"],
            "docs/releases/2026-12-20-rj006-recovery/paper-seed-2026.json": r["seed_sha256"]}
    for name, expected in pins.items():
        p = root/name
        check(not p.is_symlink() and sha256(p.read_bytes()).hexdigest()==expected, "PAPER_PIN:"+name)
    event, = r["events"]
    instant = datetime.fromisoformat
    check(r["status"] == "PAPER_ONLY" and r["disposition"] == "RED/HOLD"
          and r["selection"] == "NO_PICK" and r["official_units"] == 0
          and all(r[k] is False for k in ("forecast_registration","market_overlay",
                                         "action_authority","qualified_evidence")), "PAPER_SCOPE")
    check(event["game_id"] == "2026_15_NE_KC" and
          instant(r["cutoff_utc"]) <= instant(r["generated_utc"]) < instant(event["start_utc"])
          and all(instant(f["retrieved_utc"]) <= instant(r["cutoff_utc"]) for f in r["source"]["files"]),
          "PAPER_CLOCK")
    if archive is not None:
        check(sha256(archive.read_bytes()).hexdigest() == ARTIFACT, "PAPER_ZIP")
        with ZipFile(archive) as z:
            check(z.read("paper-output/receipt.json") == (root/RECEIPT).read_bytes()
                  and json.loads(z.read("paper-input/SOURCE_MANIFEST.json")) == r["source"], "ZIP_RECEIPT")
            for f in r["source"]["files"]:
                check(sha256(z.read("paper-input/"+f["filename"])).hexdigest() == f["sha256"], "ZIP_SOURCE")
    return dict(hosted_validation_run=50862917113, artifact_id=17463638276,
                artifact_sha256=ARTIFACT, checked_zip=archive is not None,
                policy_id=r["policy_id"], generated_utc=r["generated_utc"],
                event=event["game_id"], trigger="pull_request", scheduled_activation_proven=False,
                official_units=0, action_authority=False)


if __name__ == "__main__":
    from pathlib import Path
    import sys
    print(json.dumps(verify(Path(__file__).resolve().parents[1], Path(sys.argv[1])),indent=2))
