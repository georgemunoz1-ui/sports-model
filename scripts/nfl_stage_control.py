"""Observe and resume one interrupted scheduled NFL stage on its original runner."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.daily_nfl_recovery import memory_snapshot, utc_now, write_json


def identity(day):
    return {"date": day, "run_id": os.getenv("GITHUB_RUN_ID"), "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
            "commit": os.getenv("GITHUB_SHA")}


def load_record(path):
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        # Incomplete records from a killed writer confer no retry authority.
        return {}


def command_output(args):
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                errors="replace", timeout=5)
        if result.returncode:
            return {"status": "UNAVAILABLE", "returncode": result.returncode, "reason": result.stderr.strip()[:512]}
        return {"status": "READ", "text": result.stdout}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "UNAVAILABLE", "reason": str(exc)[:512]}


def observe_failure(started, process_ids):
    # Restrict kernel log collection to memory events during this attempt. A restricted
    # dmesg, an empty log, and a positive cgroup-wide counter mean different things.
    args = ["dmesg", "--color=never", "--time-format=iso"]
    if started:
        start = dt.datetime.fromisoformat(started).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        args.extend(["--since", start])
    kernel = command_output(args)
    kernel["scope"] = "SINCE_STAGE_START" if started else "BOOT_LOG_WITHOUT_STAGE_START"
    if kernel["status"] == "READ":
        lines = [line for line in kernel.pop("text").splitlines()
                 if re.search(r"out of memory|killed process|oom[-_ ]kill|memory cgroup", line, re.I)]
        kernel["matching_line_count"] = len(lines)
        kernel["sample_lines"] = lines[-75:]
        kernel["named_worker_pids"] = sorted({int(pid) for line in lines
                for pid in re.findall(r"\bkilled process\s+(\d+)\b", line, re.I) if int(pid) in process_ids})
    return {"collected_at_utc": utc_now(), "kernel": kernel, "memory": memory_snapshot(),
            "host_free_bytes": command_output(["free", "--bytes"]), "pressure": command_output(["cat", "/proc/pressure/memory"]),
            "cause": "UNDETERMINED_REQUIRES_CORROBORATION"}


def reap_children(group):
    """Clean up only members of the process group created for this invocation."""
    if Path(f"/proc/{group}").exists():
        # The original group leader was already waited. A recycled leader's
        # numeric PID cannot authorize signalling another running session.
        return "GROUP_ID_REUSED"
    try:
        os.killpg(group, signal.SIGTERM)
    except ProcessLookupError:
        return "NO_REMAINING_GROUP"
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            return "OWN_GROUP_EXITED_AFTER_TERM"
        time.sleep(.05)
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
        return "OWN_GROUP_EXITED_AFTER_TERM"
    return "KILL_SENT_TO_REMAINING_OWN_GROUP"


def supervise(cmd, stage, controls, day, label):
    """The stage and its descendants share one isolated process group on this Linux runner."""
    controls.mkdir(exist_ok=True, parents=True)
    record = dict(identity(day), stage=str(stage.absolute()), label=label, started_at_utc=utc_now(),
                  memory_before=memory_snapshot())
    write_json(controls / f"{label}.start.json", record)
    # If an unrelated stage exists, never adopt its checkpoint or attribute its evidence to this run.
    if stage.exists() or stage.is_symlink():
        raise FileExistsError(stage)
    proc = subprocess.Popen(cmd, start_new_session=True)
    write_json(controls / f"{label}.pid.json", {"pid": proc.pid, "process_group": proc.pid})
    rc = proc.wait()
    rec_path = stage / "stage_receipt.json"
    receipt = load_record(rec_path)
    nested = receipt.get("reason") == "RuntimeError:daily_nfl_recovery:EXIT_-9"
    killed = rc == -signal.SIGKILL or (rc == 2 and nested)
    if killed:
        record["orphan_cleanup"] = reap_children(proc.pid)
    record.update(returncode=rc, signal=(-rc if rc < 0 else None), controller_sigkill=killed,
                  pid=proc.pid, finished_at_utc=utc_now(), memory_after=memory_snapshot(),
                  stage_receipt_sha256=hashlib.sha256(rec_path.read_bytes()).hexdigest() if receipt else None)
    record["worker_interrupted"] = any(
        load_record(path).get("failure") in {"NATIVE_COMMAND_SIGNAL", "NATIVE_COMMAND_TIMEOUT"}
        for path in (stage / "commands").glob("*.receipt.json"))
    write_json(controls / f"{label}.end.json", record)
    if gh := os.getenv("GITHUB_OUTPUT"):
        with Path(gh).open("a") as out:
            out.write("worker_interrupted=" + str(record["worker_interrupted"]).lower() + "\n")
    return 128 + abs(rc) if rc < 0 else rc


def inspect(stage, controls, day, label):
    start = controls / f"{label}.start.json"
    begin = load_record(start)
    if not begin:
        return {**identity(day), "retry": False, "reason": "NO_VALID_RUN_START_RECORD",
                "resource_evidence": observe_failure(None, [])}
    if (any(begin.get(k) != v for k, v in identity(day).items()) or begin["stage"] != str(stage.absolute())
            or begin["label"] != label):
        raise ValueError("NFL_ATTEMPT_IDENTITY_CONFLICT")
    end_path = controls / f"{label}.end.json"
    end = load_record(end_path)
    pids = [end["pid"]] if end.get("pid") else []
    nested_process = load_record(stage / "controller.start.json")
    if nested_process.get("process_group") == end.get("pid") and nested_process.get("pid"):
        pids.append(nested_process["pid"])
    commands = []
    for path in sorted((stage / "commands").glob("*.receipt.json")):
        item = load_record(path)
        if not item:
            commands.append({"receipt": path.name, "status":"MISSING_OR_INCOMPLETE_RECORD"})
        if item.get("failure"):
            commands.append({"receipt": path.name, **{k: item.get(k) for k in (
                "pid", "failure", "signal", "returncode", "started_at_utc", "finished_at_utc",
                "timeout_seconds", "cgroup_oom_kill_delta")}})
            if item.get("pid"):
                pids.append(item["pid"])
    for path in sorted((stage / "commands").glob("*.pid.json")):
        if not path.with_name(path.name.replace(".pid.json", ".receipt.json")).exists():
            unfinished = load_record(path)
            if unfinished.get("pid"):
                pids.append(unfinished["pid"])
            commands.append({"pid_record": path.name, **unfinished, "terminal_receipt": False})
    details = observe_failure(begin["started_at_utc"], pids)
    # An internally retried worker has its own bounded replay. Outer retries require a
    # witnessed controller kill, a prepared state, and the same runner and input files.
    can_retry = bool(end.get("controller_sigkill") and end["orphan_cleanup"] != "GROUP_ID_REUSED"
                     and (stage / "state_binding.json").is_file()
                     and not (stage / "commands/resume-native-inference.start.json").exists() and label == "first")
    return {**identity(day), "stage": str(stage.absolute()), "stage_evidence": end, "native_controller": nested_process, "native_failures": commands,
            "retry": can_retry, "reason": "VALIDATE_PREPARED_STATE_AND_RESUME" if can_retry else "NO_ELIGIBLE_RETRY",
            "resource_evidence": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["run", "diagnose"])
    parser.add_argument("--label", choices=["first", "retry"], required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--controls", required=True, type=Path)
    parser.add_argument("--stage", required=True, type=Path)
    parser.add_argument("--checkout", type=Path)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--prior", type=Path)
    args = parser.parse_args()
    if args.operation == "diagnose":
        result = inspect(args.stage, args.controls, args.date, args.label)
        write_json(args.controls / f"{args.label}.diagnostic.json", result)
        if gh := os.getenv("GITHUB_OUTPUT"):
            with Path(gh).open("a") as out:
                out.write("retry=" + str(result["retry"]).lower() + "\n")
        print(json.dumps(result, sort_keys=True))
        return 0
    if not args.checkout or not args.inputs:
        parser.error("--inputs and --checkout are required for run")
    cmd = [sys.executable, str(ROOT / "scripts/daily_card_workflow.py"), "nfl-recovery", "--date", args.date,
           "--inputs", str(args.inputs), "--checkout", str(args.checkout), "--output", str(args.stage)]
    if args.label == "retry":
        if args.prior is None:
            parser.error("--prior is required on retry")
        proof = json.loads((args.controls / "first.diagnostic.json").read_bytes())
        if (proof.get("retry") is not True or any(proof[k] != v for k,v in identity(args.date).items())
                or proof["stage"] != str(args.prior.absolute())):
            raise ValueError("NFL_RESUME_REQUIRES_SAME_RUN_EVIDENCE")
        cmd.extend(["--resume-from", str(args.prior)])
        os.environ["NFL_AUTOMATIC_STAGE_RETRY"] = "1"
    elif args.prior:
        parser.error("--prior applies to retry only")
    return supervise(cmd, args.stage, args.controls, args.date, args.label)


if __name__ == "__main__":
    raise SystemExit(main())
