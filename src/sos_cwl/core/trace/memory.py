"""Peak memory of a job's command, sampled while it runs (with --trace)."""

from __future__ import annotations

import contextlib
import os
import threading
from pathlib import Path

import psutil

INTERVAL_S = 0.02
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")


def tree_rss_proc(pid: int) -> int:
    """Linux: the summed resident memory of a process tree, following /proc/<pid>/task/*/children, which visits
    only the tree (psutil's `children` reads every process on the host, ~200x slower)."""
    rss = 0
    pids = [pid]
    for p in pids:  # breadth-first: children are appended while iterating
        with contextlib.suppress(OSError):  # exited meanwhile
            rss += int(Path(f"/proc/{p}/statm").read_text().split()[1]) * PAGE_SIZE
            for children in Path(f"/proc/{p}/task").glob("*/children"):
                pids += map(int, children.read_text().split())
    return rss


def tree_rss_psutil(pid: int) -> int:
    """Elsewhere: the same through psutil."""
    rss = 0
    with contextlib.suppress(psutil.Error):  # exited meanwhile
        root = psutil.Process(pid)
        for process in [root, *root.children(recursive=True)]:
            with contextlib.suppress(psutil.Error):
                rss += process.memory_info().rss
    return rss


# /proc/<pid>/task/<tid>/children needs a kernel with CONFIG_PROC_CHILDREN (the default of common distributions).
tree_rss = tree_rss_proc if Path(f"/proc/self/task/{os.getpid()}/children").exists() else tree_rss_psutil


class MemorySampler(threading.Thread):
    """The peak of the summed resident memory of a process tree (a process and its descendants), sampled every
    INTERVAL_S until `stop`. Covers multi-process tools; misses shorter peaks."""

    def __init__(self, pid: int):
        super().__init__(name=f"memory-sampler-{pid}", daemon=True)
        self.pid = pid
        self.peak: int | None = None  # None: the command exited before the first sample
        self._stopped = threading.Event()
        self.start()

    def run(self) -> None:
        while not self._stopped.is_set():
            rss = tree_rss(self.pid)
            if rss > (self.peak or 0):
                self.peak = rss
            self._stopped.wait(INTERVAL_S)

    def stop(self) -> int | None:
        self._stopped.set()
        self.join()
        return self.peak
