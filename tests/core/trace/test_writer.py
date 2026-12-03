"""TraceWriter: appending records."""

import json
import subprocess
import sys

from sos_cwl.core.trace import TraceWriter


def test_every_record_gets_the_run_id(tmp_path):
    path = tmp_path / "t.jsonl"
    trace = TraceWriter(str(path), run_id="r1")
    trace.write("check", step="s", duration_ms=1.5)
    trace.close()
    assert [json.loads(line) for line in path.read_text().splitlines()] == [
        {"record": "check", "run_id": "r1", "step": "s", "duration_ms": 1.5}
    ]


def test_concurrent_runs_append_whole_records(tmp_path):
    """Records larger than any write buffer, from several processes at once, stay one line each."""
    path = tmp_path / "t.jsonl"
    script = (
        "import sys; from sos_cwl.core.trace import TraceWriter\n"
        "trace = TraceWriter(sys.argv[1], run_id=sys.argv[2])\n"
        "for i in range(200): trace.write('big', i=i, payload='x' * 20000)\n"
        "trace.close()\n"
    )
    runs = [subprocess.Popen([sys.executable, "-c", script, str(path), f"r{n}"]) for n in range(4)]
    assert all(run.wait() == 0 for run in runs)
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(records) == 4 * 200


def test_disabled_trace_writes_nothing():
    trace = TraceWriter(None)
    trace.write("check", step="s")
    assert not trace.enabled
    trace.close()
