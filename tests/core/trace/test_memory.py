"""The memory of a process tree."""

import subprocess
import sys

import pytest

from sos_cwl.core.trace import memory

MIB = 2**20


@pytest.mark.skipif(memory.tree_rss is not memory.tree_rss_proc, reason="needs /proc/<pid>/task/*/children")
def test_proc_and_psutil_agree():
    """On a sleeping tree (sh -> python3 holding 100 MiB), whose memory does not change between the two calls."""
    grandchild = "import time; x = b'x' * 100 * 2**20; print(flush=True); time.sleep(10)"
    child = subprocess.Popen(["sh", "-c", f'{sys.executable} -c "{grandchild}"; true'], stdout=subprocess.PIPE)
    try:  # `; true` keeps sh from exec-ing python
        child.stdout.readline()  # allocated
        assert memory.tree_rss_proc(child.pid) == memory.tree_rss_psutil(child.pid) > 100 * MIB
    finally:
        child.kill()
        child.wait()
