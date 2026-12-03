"""Writing the run trace's records (see the package)."""

from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any


def now_ns() -> int:
    return time.perf_counter_ns()


def duration_ms(t_start: int, t_end: int) -> float:
    return (t_end - t_start) / 1e6


class TraceWriter:
    """Appends records to the trace file; with path=None all writes are no-ops.

    Each record is a single `write` to a file opened with O_APPEND, so records of concurrent threads, and of
    concurrent runs appending to the same file, do not interleave (on a local file system, not on NFS). Every
    record gets the `run_id`, so the records of several runs in one file stay apart.
    """

    def __init__(self, path: str | None, run_id: str | None = None):
        self.run_id = run_id or uuid.uuid4().hex
        self.path = Path(path).absolute() if path else None
        self._fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644) if path else None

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

    def close(self) -> None:
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)
