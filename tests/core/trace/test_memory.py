"""The memory of a process tree, and the sampler process."""

import logging
import resource
import subprocess
import sys
import threading
import time

import pytest

from sos_cwl.core.trace import MemorySampler, memory

MIB = 2**20
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="memory is measured on Linux only")


def sampled_peak(command, sampler):
    """Only the sampled peak, without the kernel's of the largest process (`MemorySampler.wait` takes both)."""
    with subprocess.Popen(command) as child:
        sampler._start(child.pid)
        child.wait()
        return sampler._stop(child.pid)


def test_peak_of_the_tree():
    """sh -> python3 holding 200 MiB for a while."""
    with MemorySampler() as sampler:
        peak = sampled_peak(
            ["sh", "-c", f"{sys.executable} -c \"x = b'x' * 200 * 2**20; import time; time.sleep(0.3)\"; true"], sampler
        )
    assert 200 * MIB <= peak <= 250 * MIB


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
        sampler._start(child.pid)
        assert sampler._stop(child.pid) is None


def test_a_dead_sampler_gives_no_peak(caplog):
    """The jobs run on without their peaks; one warning."""
    sampler = MemorySampler()
    sampler._process.kill()
    sampler._process.wait()
    with caplog.at_level(logging.WARNING, logger="cwltool"):
        for code in (0, 3):
            with subprocess.Popen(["sh", "-c", f"exit {code}"]) as child:
                assert sampler.wait(child) is None  # `sh` has only the runner's peak, which is not counted
                assert child.returncode == code
    assert caplog.text.count("Memory sampler") == 1 and "exit code -9" in caplog.text
    sampler.close()


# ---------------------------------------------------------------- the kernel's peak of the largest process


def runner_peak_mib():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss >> 10


def test_largest_process_peak_of_a_short_lived_grandchild():
    """Held for no time, so between samples; the kernel records it for its parent (sh), which waits for it."""
    mib = runner_peak_mib() + 200
    with subprocess.Popen(["sh", "-c", f"{sys.executable} -c \"x = b'x' * {mib} * 2**20\"; true"]) as child:
        assert mib * MIB <= memory._wait_for_largest_process_peak(child) <= (mib + 50) * MIB
        assert child.returncode == 0


def test_no_largest_process_peak_below_the_runners():
    """`true` inherits the runner's peak; that is not the command's."""
    with subprocess.Popen(["true"]) as child:
        assert memory._wait_for_largest_process_peak(child) is None


@pytest.mark.parametrize(("command", "code"), [("exit 3", 3), ("kill -9 $$", -9)])
def test_exit_code_as_popen_wait(command, code):
    with subprocess.Popen(["sh", "-c", command]) as child:
        memory._wait_for_largest_process_peak(child)
        assert child.returncode == code == child.wait()


def test_reaped_already():
    with subprocess.Popen(["true"]) as child:
        child.wait()
        assert memory._wait_for_largest_process_peak(child) is None


def test_wait_takes_the_larger_peak():
    """A short-lived grandchild above the runner's peak: the kernel's; a long-lived tree of two: the sampled sum."""
    mib = runner_peak_mib() + 200
    hold = "import time; x = b'x' * 100 * 2**20; time.sleep(0.5)"
    with MemorySampler() as sampler:
        with subprocess.Popen(["sh", "-c", f"{sys.executable} -c \"x = b'x' * {mib} * 2**20\"; true"]) as child:
            assert sampler.wait(child) >= mib * MIB
        with subprocess.Popen(
            ["sh", "-c", f'{sys.executable} -c "{hold}" & {sys.executable} -c "{hold}"; wait']
        ) as child:
            assert sampler.wait(child) >= 200 * MIB
