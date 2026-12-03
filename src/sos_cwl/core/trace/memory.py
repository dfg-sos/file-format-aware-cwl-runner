"""Peak memory of the jobs' commands (with --trace, Linux only): `MemorySampler.wait` takes the larger of two lower
bounds,

- sampled while the command runs (`tree_memory`): covers tools whose processes add up, but may miss short-lived
  processes. Sampled in a process of its own (`serve`, this file run as a script), as a thread in the runner would
  wait for cwltool's GIL on every /proc read (~170 ms instead of 20 ms per sample);
- recorded by the kernel once the command exited (`_wait_for_largest_process_peak`): the peak of its largest process,
  also of short-lived ones, but only where above the runner's own peak.
"""

from __future__ import annotations

import contextlib
import logging
import os
import resource
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

INTERVAL_S = 0.02

_logger = logging.getLogger("cwltool")  # where cwltool logs its jobs


def tree_memory(pid: int) -> int:
    """A lower bound of the peak memory of a process tree (a process and its descendants) so far: its summed resident
    memory, or the largest peak of one of its processes (VmHWM, since its exec), if that is larger. So a process seen
    once gives its peak, however short. Follows /proc/<pid>/task/*/children (a kernel with CONFIG_PROC_CHILDREN, the
    default of common distributions), which visits only the tree, not every process on the host."""
    rss = largest_process_peak = 0
    pids = [pid]
    for p in pids:  # breadth-first: children are appended while iterating
        with contextlib.suppress(OSError):  # exited meanwhile
            for line in Path(f"/proc/{p}/status").read_text().splitlines():  # a zombie has neither field
                key, _, value = line.partition(":")
                if key == "VmRSS":
                    rss += int(value.split()[0]) * 1024  # kB
                elif key == "VmHWM":
                    largest_process_peak = max(largest_process_peak, int(value.split()[0]) * 1024)
            for thread in os.listdir(f"/proc/{p}/task"):  # not Path.glob: ~5x slower with many threads
                with open(f"/proc/{p}/task/{thread}/children") as children:
                    pids += map(int, children.read().split())
    return max(rss, largest_process_peak)


def _wait_for_largest_process_peak(process: subprocess.Popen[str]) -> int | None:
    """Waits for `process` to exit, as `Popen.wait` does, and returns the largest peak resident memory of one
    process in its tree: the kernel's ru_maxrss of it and its waited-for descendants (Apptainer's starter waits for
    its children). A child inherits its parent's peak (fork, then exec), so only a value above the runner's own peak
    is the command's; None otherwise."""
    with process._waitpid_lock:  # type: ignore[attr-defined]  # as Popen.wait: a poll() meanwhile must not reap it
        if process.returncode is not None:  # reaped already: no rusage
            return None
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
    if usage.ru_maxrss <= resource.getrusage(resource.RUSAGE_SELF).ru_maxrss:
        return None
    return usage.ru_maxrss * 1024  # KiB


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
                    peaks[int(pid)] = tree_memory(int(pid))  # at once, for commands shorter than a round
                else:
                    print(peaks.pop(int(pid), 0), flush=True)
            if time.monotonic() >= next_sample:
                for root, peak in peaks.items():
                    peaks[root] = max(peak, tree_memory(root))
                next_sample = time.monotonic() + INTERVAL_S


class MemorySampler:
    """The runner's end of the sampler process, shared by the threads of parallel jobs: `wait` for a command and get
    its peak memory."""

    def __init__(self) -> None:
        # -P: not this file's directory on sys.path, where its siblings could shadow modules
        self._process = subprocess.Popen(
            [sys.executable, "-P", __file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
        )
        self._lock = threading.Lock()
        self._gone = False  # then the jobs run on without peaks

    def wait(self, process: subprocess.Popen[str]) -> int | None:
        """Waits for `process` to exit, as `Popen.wait` does, and returns the peak memory of its tree: the larger of
        the sampled one and the kernel's of its largest process; None if neither."""
        self._start(process.pid)
        try:
            largest_process_peak = _wait_for_largest_process_peak(process)
        finally:
            sampled_peak = self._stop(process.pid)
        return max(sampled_peak or 0, largest_process_peak or 0) or None

    def _start(self, pid: int) -> None:
        """Sample the tree of `pid` from now on."""
        with self._lock, contextlib.suppress(OSError):  # the sampler is gone: `_stop` warns
            assert self._process.stdin
            self._process.stdin.write(f"start {pid}\n")

    def _stop(self, pid: int) -> int | None:
        """The sampled peak of the tree of `pid` since `_start`; None if not sampled."""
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
