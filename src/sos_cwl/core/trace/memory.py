"""Peak memory of the jobs' commands, sampled while they run (with --trace).

One sampler process serves all jobs of a run: sampling threads in the runner would share the GIL with cwltool,
which keeps it busy, and each /proc read waits for it (~170 ms instead of 20 ms per sample with one job, ~370 ms
with 16). Run as a script, this file is that process (`serve`).
"""

from __future__ import annotations

import contextlib
import logging
import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

INTERVAL_S = 0.02

_logger = logging.getLogger("cwltool")  # where cwltool logs its jobs


def tree_memory_proc(pid: int) -> int:
    """Linux: a lower bound of the peak memory of a process tree (a process and its descendants) so far: its summed
    resident memory, or the largest peak of one of its processes (VmHWM, since its exec), if that is larger. So a
    process seen once gives its peak, however short. Follows /proc/<pid>/task/*/children, which visits only the tree
    (psutil's `children` reads every process on the host, ~200x slower)."""
    rss = largest_process_peak = 0
    pids = [pid]
    for p in pids:  # breadth-first: children are appended while iterating
        with contextlib.suppress(OSError):  # exited meanwhile
            kib = {
                key: int(value.split()[0])
                for key, value in (line.split(":", 1) for line in Path(f"/proc/{p}/status").read_text().splitlines())
                if key in ("VmRSS", "VmHWM")  # none of a zombie
            }
            rss += kib.get("VmRSS", 0) * 1024
            largest_process_peak = max(largest_process_peak, kib.get("VmHWM", 0) * 1024)
            for children in Path(f"/proc/{p}/task").glob("*/children"):
                pids += map(int, children.read_text().split())
    return max(rss, largest_process_peak)


def tree_memory_psutil(pid: int) -> int:
    """Elsewhere: the summed resident memory of the tree, through psutil (no processes' peaks)."""
    rss = 0
    with contextlib.suppress(psutil.Error):  # exited meanwhile
        root = psutil.Process(pid)
        for process in [root, *root.children(recursive=True)]:
            with contextlib.suppress(psutil.Error):
                rss += process.memory_info().rss
    return rss


# /proc/<pid>/task/<tid>/children needs a kernel with CONFIG_PROC_CHILDREN (the default of common distributions).
tree_memory = tree_memory_proc if Path(f"/proc/self/task/{os.getpid()}/children").exists() else tree_memory_psutil


def serve() -> None:
    """The sampler process: reads `start <pid>` and `stop <pid>` lines on stdin and answers each `stop` on stdout
    with the peak of that tree's `tree_memory` (0: the command exited before the first sample). Samples each started
    tree every INTERVAL_S; ends when stdin closes."""
    peaks: dict[int, int] = {}
    next_sample = time.monotonic()
    with open(sys.stdin.fileno(), "rb", buffering=0) as commands:  # unbuffered: what select sees is not read yet
        while True:
            if select.select([commands], [], [], max(0.0, next_sample - time.monotonic()))[0]:
                line = commands.readline()
                if not line:
                    return
                command, pid = line.split()
                if command == b"start":
                    peaks[int(pid)] = 0
                else:
                    print(peaks.pop(int(pid), 0), flush=True)
            if time.monotonic() >= next_sample:
                for root, peak in peaks.items():
                    peaks[root] = max(peak, tree_memory(root))
                next_sample = time.monotonic() + INTERVAL_S


class MemorySampler:
    """The runner's end of the sampler process, shared by the threads of parallel jobs. Covers multi-process tools;
    misses processes that start and exit between two samples."""

    def __init__(self) -> None:
        # -P: not this file's directory on sys.path, where its siblings could shadow modules
        self._process = subprocess.Popen(
            [sys.executable, "-P", __file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
        )
        self._lock = threading.Lock()
        self._gone = False  # then the jobs run on without peaks

    def start(self, pid: int) -> None:
        """Sample the tree of `pid` from now on."""
        with self._lock, contextlib.suppress(OSError):  # the sampler is gone: `stop` warns
            assert self._process.stdin
            self._process.stdin.write(f"start {pid}\n")

    def stop(self, pid: int) -> int | None:
        """The peak of the tree of `pid` since `start`; None if not sampled."""
        with self._lock:
            if self._gone:
                return None
            with contextlib.suppress(OSError):
                assert self._process.stdin and self._process.stdout
                self._process.stdin.write(f"stop {pid}\n")
                if answer := self._process.stdout.readline():  # empty at its end
                    return int(answer) or None
            self._gone = True
            _logger.warning(
                "Memory sampler (pid %s) is gone (exit code %s): peak_memory_bytes is null for this and later jobs",
                self._process.pid,
                self._process.poll(),
            )
            return None

    def close(self) -> None:
        with contextlib.suppress(OSError):
            assert self._process.stdin
            self._process.stdin.close()  # ends `serve`
        self._process.wait()

    def __enter__(self) -> MemorySampler:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl-C reaches the whole process group; the runner closes us
    serve()
