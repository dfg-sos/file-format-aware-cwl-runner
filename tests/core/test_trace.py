import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest
from cwltool.context import RuntimeContext
from cwltool.docker import DockerCommandLineJob
from cwltool.job import CommandLineJob

from sos_cwl.core import memory, runner
from sos_cwl.core.job import JobRun
from sos_cwl.core.trace import RunInfo, TraceWriter

CWL = Path(__file__).parent / "cwl"
MIB = 2**20


@pytest.fixture
def run_info() -> RunInfo:
    return RunInfo(versions={"cwltool": "1"}, extensions=["format-validation"], arguments={"mode": "basic"})


def test_trace_starts_with_the_run_record(tmp_path, run_info):
    path = tmp_path / "t.jsonl"
    trace = TraceWriter(str(path), run_info, run_id="r1")
    trace.write("check", step="s", duration_ms=1.5)
    trace.close()
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r["record"] for r in lines] == ["run", "check"]
    assert all(r["run_id"] == "r1" for r in lines)
    assert lines[0]["versions"] == {"cwltool": "1"}
    assert lines[0]["extensions"] == ["format-validation"]
    assert lines[0]["arguments"] == {"mode": "basic"}


def test_concurrent_runs_append_whole_records(tmp_path):
    """Records larger than any write buffer, from several processes at once, stay one line each."""
    path = tmp_path / "t.jsonl"
    script = (
        "import sys; from sos_cwl.core.trace import RunInfo, TraceWriter\n"
        "trace = TraceWriter(sys.argv[1], RunInfo({}, [], {}), run_id=sys.argv[2])\n"
        "for i in range(200): trace.write('big', i=i, payload='x' * 20000)\n"
        "trace.close()\n"
    )
    runs = [subprocess.Popen([sys.executable, "-c", script, str(path), f"r{n}"]) for n in range(4)]
    assert all(run.wait() == 0 for run in runs)
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(records) == 4 * 201


def test_disabled_trace_writes_nothing(run_info):
    trace = TraceWriter(None, run_info)
    trace.write("check", step="s")
    assert not trace.enabled
    trace.close()


# ---------------------------------------------------------------- the `job` record


def run_allocate(tmp_path, mib, code=0):
    trace = tmp_path / "t.jsonl"
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"mib": mib, "code": code}))
    args = ["--quiet", "--no-container", "--outdir", str(tmp_path / "out"), "--trace", str(trace)]
    rc = runner.main([*args, str(CWL / "allocate.cwl"), str(job)], extensions=[])
    [record] = [r for r in map(json.loads, trace.read_text().splitlines()) if r["record"] == "job"]
    return rc, record


def test_exit_code_status_and_command_time(tmp_path):
    rc, record = run_allocate(tmp_path, mib=1)
    assert rc == 0
    assert record["exit_code"] == 0 and record["status"] == "success"
    assert 300 <= record["command_ms"] <= record["duration_ms"]  # the command sleeps 0.3 s


def test_failing_command(tmp_path):
    rc, record = run_allocate(tmp_path, mib=1, code=3)
    assert rc != 0
    assert record["exit_code"] == 3 and record["status"] == "permanentFail"


@pytest.mark.parametrize("mib", [1, 200])
def test_peak_memory_of_the_process_tree(tmp_path, mib):
    """The grandchild's allocation plus the interpreters (sh, python3), nothing of the runner."""
    rc, record = run_allocate(tmp_path, mib=mib)
    assert rc == 0
    assert mib * MIB <= record["peak_memory_bytes"] <= (mib + 50) * MIB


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


def traced(job_class, runtime_context, run_info):
    """A JobRun with tracing attached, of a job not built by cwltool."""
    job = job_class.__new__(job_class)
    job.name = "j"
    job.output_callback = None
    run = JobRun(None, job, "s", TraceWriter(None, run_info))
    run.attach_tracing(runtime_context)
    return run


def test_no_memory_samples_of_daemon_containers(run_info):
    """Their processes are not in the tree of the process cwltool starts (udocker's are)."""
    assert traced(CommandLineJob, RuntimeContext(), run_info).sample_memory
    assert not traced(DockerCommandLineJob, RuntimeContext(), run_info).sample_memory
    udocker = RuntimeContext({"user_space_docker_cmd": "udocker"})
    assert traced(DockerCommandLineJob, udocker, run_info).sample_memory


@pytest.mark.parametrize(("job_class", "sampled"), [(CommandLineJob, True), (DockerCommandLineJob, False)])
def test_cwltool_monitor_only_where_we_do_not_sample(run_info, caplog, job_class, sampled):
    """Where we sample, cwltool's monitor would only sample again; Docker's also removes the cidfile."""
    run = traced(job_class, RuntimeContext(), run_info)
    monitored = []
    with caplog.at_level(logging.INFO, logger="cwltool"):
        run._monitor(monitored.append, subprocess.Popen(["sleep", "0.1"]))
    assert bool(monitored) is not sampled
    assert run.measured.exit_code == 0
    assert ("Max memory used" in caplog.text) is sampled  # the line cwltool's monitor logs
