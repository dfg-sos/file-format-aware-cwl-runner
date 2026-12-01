"""The run trace (`--trace FILE.jsonl`): what happened in a run, one JSON object per line.

Every record has `record` (its kind) and `run_id`. The core writes `run` (environment, versions, arguments),
`job` (how a job ran, see job.py), `cached` and `hook` (how long an extension's job hook took); extensions add their
own observations through `JobContext.record`. Records of one run join on `run_id`, `step` and `job`.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import time
import uuid
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from typing import Any


def now_ns() -> int:
    return time.perf_counter_ns()


def duration_ms(t_start: int, t_end: int) -> float:
    return (t_end - t_start) / 1e6


@dataclass(frozen=True)
class RunInfo:
    """What a run was started with; written to the `run` record."""

    versions: dict[str, str | None]  # distribution -> version (None if not installed)
    extensions: list[str]
    arguments: dict[str, Any]  # every recorded argument destination -> its parsed value


class TraceWriter:
    """Appends records to the trace file; with path=None all writes are no-ops.

    Each record is a single `write` to a file opened with O_APPEND, so records of concurrent threads, and of
    concurrent runs appending to the same file, do not interleave (on a local file system, not on NFS). Opening a
    trace writes its `run` record first, so every trace says what it was run with.
    """

    def __init__(self, path: str | None, run: RunInfo, run_id: str | None = None):
        self.run_id = run_id or uuid.uuid4().hex
        self._fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644) if path else None
        self._run_record(run)

    @property
    def enabled(self) -> bool:
        return self._fd is not None

    def write(self, record_type: str, **fields: Any) -> None:
        if self._fd is None:
            return
        line = json.dumps({"record": record_type, "run_id": self.run_id, **fields}, default=str)
        os.write(self._fd, (line + "\n").encode())

    @contextlib.contextmanager
    def timed(self, record_type: str, **fields: Any) -> Iterator[dict[str, Any]]:
        """Writes a record with the duration of the `with` body (also if it raises); the body can add fields."""
        t_start = now_ns()
        try:
            yield fields
        finally:
            t_end = now_ns()
            self.write(record_type, **fields, t_start=t_start, t_end=t_end, duration_ms=duration_ms(t_start, t_end))

    def _run_record(self, run: RunInfo) -> None:
        """First record of a run: environment, package versions, extensions and their arguments."""
        self.write(
            "run",
            wall_time=time.time(),
            python=platform.python_version(),
            host=platform.node(),
            platform=platform.platform(),
            machine=platform.machine(),
            processor=platform.processor(),
            cpu_count=os.cpu_count(),
            **asdict(run),
        )

    def close(self) -> None:
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)
