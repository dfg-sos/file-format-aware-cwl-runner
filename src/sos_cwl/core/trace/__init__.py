"""The run trace (`--trace FILE.jsonl`): what happened in a run, one JSON object per line.

Every record has `record` (its kind) and `run_id`. The core writes `run` (environment, versions, arguments),
`job` (how a job ran, on what inputs), `cached` and `hook` (how long an extension's job hook took); extensions add
their own observations through `JobContext.record`. Records of one run join on `run_id`, `step` and `job`.

Next to the trace, `FILE.logs/<run_id>/<job>/` holds what a job wrote to the streams its tool does not declare
(`stdout.log`, `stderr.log`); its `job` record names them.

    writer.py   TraceWriter: appends the records
    run.py      RunTrace: the `run` record, what a run was started with
    job.py      JobTrace: one job's `job` record and logs
    inputs.py   what CWL knows about a job's inputs, for its `job` record
    memory.py   MemorySampler: the peak memory of the jobs' commands, sampled in a process of its own
    memory_wrapper.py  wraps each command to trace its memory: the kernel's peak of its largest process
"""

from .job import JobTrace
from .memory import MemorySampler
from .run import RunTrace
from .writer import TraceWriter

__all__ = ["JobTrace", "MemorySampler", "RunTrace", "TraceWriter"]
