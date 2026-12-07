"""Read back the exact staged candidate inside the checked-out GitHub Actions job."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import daily_card_workflow as workflow
from scripts.verify_single_card_display import check

ROOT = Path(__file__).resolve().parents[1]
REPO = "georgemunoz1-ui/sports-model"
WORKFLOWS = {"daily-card", "emergency-card", "diagnostic-shadow-card"}


def hosted_identity(workflow_name):
    # Read-only Actions lookup. Environment flags and a local PASS file are insufficient.
    if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_REPOSITORY") != REPO
            or workflow_name not in WORKFLOWS):
        raise ValueError("HOSTED_RUN_REQUIRED")
    run, attempt = (str(int(os.environ[k])) for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    value = subprocess.run(["gh","api",f"repos/{REPO}/actions/runs/{run}/attempts/{attempt}"],
                           check=True,capture_output=True)
    meta = json.loads(value.stdout)
    head = subprocess.run(["git","rev-parse","HEAD"],cwd=ROOT,check=True,capture_output=True,text=True).stdout.strip()
    if (meta["repository"]["full_name"] != REPO or str(meta["id"]) != run or str(meta["run_attempt"]) != attempt
            or meta["head_sha"] != head or os.environ.get("GITHUB_SHA") != head
            or meta["event"] != os.environ.get("GITHUB_EVENT_NAME")
            or meta["path"] != f".github/workflows/{workflow_name}.yml" or meta["head_repository"]["full_name"] != REPO):
        raise ValueError("HOSTED_SMOKE_WRONG_RUN")
    return {"repository":REPO, "head_sha":head, "run_id":run, "run_attempt":attempt, "workflow":meta["path"],
            "event":meta["event"], "head_branch":meta["head_branch"]}


def verify_zip(path, directory):
    expected = {f.relative_to(directory).as_posix(): f for f in directory.rglob("*") if f.is_file()}
    with ZipFile(path) as archive:
        members = [entry for entry in archive.infolist() if not entry.is_dir()]
        names = [entry.filename for entry in members]
        if not names or len(names) != len(set(names)) or set(names) != set(expected):
            raise ValueError("HOSTED_CANDIDATE_FILE_CENSUS")
        for entry in members:
            if entry.file_size != expected[entry.filename].stat().st_size:
                raise ValueError("HOSTED_CANDIDATE_FILE_SIZE")
            with archive.open(entry) as stored, expected[entry.filename].open("rb") as local:
                if hashlib.file_digest(stored, "sha256").digest() != hashlib.file_digest(local, "sha256").digest():
                    raise ValueError("HOSTED_CANDIDATE_FILE_DIGEST")
    return len(members)


def readback(name, run, directory):
    artifact = str(int(os.environ["CANDIDATE_ARTIFACT_ID"]))
    endpoint = f"repos/{REPO}/actions/artifacts/{artifact}"
    info = json.loads(subprocess.check_output(["gh", "api", endpoint]))
    archive_digest = os.environ["CANDIDATE_ARTIFACT_DIGEST"].removeprefix("sha256:")
    if (str(info["id"]) != artifact or info["expired"] or info["digest"] != "sha256:" + archive_digest
            or str(info["workflow_run"]["id"]) != run["run_id"] or info["workflow_run"]["head_sha"] != run["head_sha"]
            or info["name"] != f"unverified-{name}-{run['run_id']}-{run['run_attempt']}"):
        raise ValueError("HOSTED_CANDIDATE_METADATA")
    with TemporaryDirectory() as work:
        path = Path(work) / "candidate.zip"
        with path.open("xb") as dest:
            subprocess.run(["gh", "api", endpoint + "/zip"], check=True, stdout=dest)
        with path.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != archive_digest:
                raise ValueError("HOSTED_CANDIDATE_ARCHIVE_DIGEST")
        count = verify_zip(path, directory)
    return {"id": artifact, "sha256": archive_digest, "file_count": count}


def smoke(name, candidate, inputs=None, day=None, card=None, review=None):
    run = hosted_identity(name)
    if name == "daily-card":
        workflow.verify_manifest(candidate)
        checked = workflow.verify_aggregate_display(inputs, candidate, day)
        if checked != workflow.read(candidate / "display-verification.json"):
            raise ValueError("HOSTED_DISPLAY_RECEIPT")
        files = checked["files"]
        sources = checked["sources"]
    else:
        checked = check(card, review, candidate, verify_only=True)
        files = {k:checked[k] for k in ("html_sha256","summary_sha256","provenance_sha256")}
        sources = {k:checked[k] for k in ("native_card_sha256","forecast_review_sha256","native_provenance_sha256")}
    return {"schema":"sports.hosted_card_smoke.v1", "scope":"Hosted immutable candidate readback",
            "candidate_artifact":readback(name, run, candidate),
            "run":run, "source_hashes":sources, "file_hashes":files, "wagering_authority":"OFF"}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("workflow", choices=sorted(WORKFLOWS))
    p.add_argument("candidate", type=Path)
    p.add_argument("--inputs",type=Path)
    p.add_argument("--date")
    p.add_argument("--card",type=Path)
    p.add_argument("--review",type=Path)
    p.add_argument("--receipt",type=Path,required=True)
    args=p.parse_args()
    match=smoke(args.workflow,args.candidate,args.inputs,args.date,args.card,args.review)
    with args.receipt.open("x") as file:
        json.dump(match,file,sort_keys=True,indent=2)
