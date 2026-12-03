"""The memory of a process tree, and the sampler process."""

import logging
import subprocess
import sys
import threading
import time

import pytest

from sos_cwl.core.trace import MemorySampler, memory

MIB = 2**20
needs_proc = pytest.mark.skipif(
    memory.tree_memory is not memory.tree_memory_proc, reason="needs /proc/<pid>/task/*/children"
)


@needs_proc
def test_proc_and_psutil_agree():
    """On a sleeping tree (sh -> python3 holding 100 MiB), whose memory does not change between the two calls."""
    grandchild = "import time; x = b'x' * 100 * 2**20; print(flush=True); time.sleep(10)"
    child = subprocess.Popen(["sh", "-c", f'{sys.executable} -c "{grandchild}"; true'], stdout=subprocess.PIPE)
    try:  # `; true` keeps sh from exec-ing python
        child.stdout.readline()  # allocated
        assert memory.tree_memory_proc(child.pid) == memory.tree_memory_psutil(child.pid) > 100 * MIB
    finally:
        child.kill()
        child.wait()


def sampled_peak(command, sampler):
    with subprocess.Popen(command) as child:
        sampler.start(child.pid)
        child.wait()
        return sampler.stop(child.pid)


def test_peak_of_the_tree():
    """sh -> python3 holding 200 MiB for a while."""
    with MemorySampler() as sampler:
        peak = sampled_peak(
            ["sh", "-c", f"{sys.executable} -c \"x = b'x' * 200 * 2**20; import time; time.sleep(0.3)\"; true"], sampler
        )
    assert 200 * MIB <= peak <= 250 * MIB


@needs_proc
def test_peak_shorter_than_the_interval():
    """Allocated and freed between two samples: the process's own peak (VmHWM) still counts."""
    code = "x = b'x' * 200 * 2**20; del x; import time; time.sleep(0.3)"
    with MemorySampler() as sampler:
        assert sampled_peak([sys.executable, "-c", code], sampler) >= 200 * MIB


def test_parallel_jobs_with_a_busy_runner():
    """16 parallel jobs, each with a short-lived process holding 100 MiB for 0.1 s (as Apptainer's unsquashfs), while
    the runner's main thread is busy, as cwltool's is. The sampler is a process of its own, so its sampling does not
    wait for the runner's GIL (sampling threads in the runner took ~370 ms per sample here)."""
    peak = "x = b'x' * 100 * 2**20; import time; time.sleep(0.1)"
    command = ["sh", "-c", f'sleep 0.3; {sys.executable} -c "{peak}"; sleep 0.3']
    peaks = []
    with MemorySampler() as sampler:
        threads = [threading.Thread(target=lambda: peaks.append(sampled_peak(command, sampler))) for _ in range(16)]
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            sum(range(10_000))
    assert len(peaks) == 16 and all(p >= 100 * MIB for p in peaks)


def test_exited_before_the_first_sample():
    with MemorySampler() as sampler:
        child = subprocess.Popen(["true"])
        child.wait()
        time.sleep(0.05)
        sampler.start(child.pid)
        assert sampler.stop(child.pid) is None


def test_a_dead_sampler_gives_no_peak(caplog):
    """The jobs run on without their peaks; one warning."""
    sampler = MemorySampler()
    sampler._process.kill()
    sampler._process.wait()
    with caplog.at_level(logging.WARNING, logger="cwltool"):
        for pid in (1, 2):
            sampler.start(pid)
            assert sampler.stop(pid) is None
    assert caplog.text.count("Memory sampler") == 1 and "exit code -9" in caplog.text
    sampler.close()
