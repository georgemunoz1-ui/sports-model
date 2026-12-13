"""Bound failure-only command details. Never include arguments or environment."""
from pathlib import Path
import re
import time


class StageFailure(RuntimeError):
    def __init__(self, name, rc, started, log):
        super().__init__(f"{name}:EXIT_{rc}")
        log.seek(0, 2)
        log.seek(max(0, log.tell() - 4096))
        tail = log.read().decode("utf-8", errors="replace")
        lines = [line for line in tail.splitlines() if not re.search(
            r"(?i)token|secret|password|signature|authorization|api[_-]?key|https?://|cookie|bearer", line)]
        memory = {}
        for key in ("memory.current", "memory.peak", "memory.max", "memory.events"):
            try:
                memory[key] = (Path("/sys/fs/cgroup") / key).read_text().strip()[:512]
            except OSError:
                memory[key] = None
        self.diagnostic = dict(command=name, exit_code=rc, signal=-rc if rc < 0 else None,
                               elapsed_seconds=time.monotonic() - started, cgroup=memory,
                               stderr_tail="\n".join(lines[-20:])[-2048:],
                               cause="UNDETERMINED")
