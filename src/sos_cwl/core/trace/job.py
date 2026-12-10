"""With --trace, one cwltool job: its `job` record and logs. `JobTrace.attach` replaces methods of cwltool's job
object (no fork of cwltool, see docs/core.md) and sets the streams its tool does not declare:

    run              the whole job: the `job` record, with the job's inputs (inputs.py)
    _execute         its monitor_function gets the command's process: exit code, command time, peak memory
                     (`CommandMeasurement`, the memory from the run's `MemorySampler`); replaces cwltool's memory
                     monitor where it samples, and there puts the sampler's `command_prefix` in front of the command
    output_callback  cwltool's status
    stdout, stderr   where the tool declares none: the run's logs directory

It works on the job's `JobContext`: records go through it, and it gets the measurement once the command exited.
"""

from __future__ import annotations

import functools
import logging
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cwltool.context import RuntimeContext
from cwltool.docker import DockerCommandLineJob

from ..extension import CommandMeasurement, JobContext
from .inputs import job_inputs
from .memory import MemorySampler
from .writer import duration_ms, now_ns

_logger = logging.getLogger("cwltool")


@dataclass
class JobTrace:
    """How one cwltool job ran; written as its `job` record when it ends."""

    ctx: JobContext
    memory_sampler: MemorySampler | None  # None: not sampled
    measured: CommandMeasurement = field(default_factory=CommandMeasurement)  # in `ctx` once the command exited
    status: str | None = None  # cwltool's processStatus (success, permanentFail, ...)
    # the job's logs, relative to the trace's directory; None where the tool declares the stream
    stdout_log: str | None = None
    stderr_log: str | None = None

    @classmethod
    def attach(
        cls,
        ctx: JobContext,
        runtime_context: RuntimeContext,
        trace_dir: Path,
        logs_dir: Path,
        memory_sampler: MemorySampler | None,
    ) -> JobTrace:
        """Measure the job of `ctx` and log its undeclared streams to `trace_dir/logs_dir/<job>/`. Memory is sampled
        if the command's processes descend from the one cwltool starts: not so for the containers of a Docker or
        Podman daemon; udocker runs them as children."""
        sampled = not isinstance(ctx.job, DockerCommandLineJob) or bool(runtime_context.user_space_docker_cmd)
        job_trace = cls(ctx, memory_sampler if sampled else None)
        ctx.job.run = functools.partial(job_trace._run, ctx.job.run)  # type: ignore[method-assign]
        ctx.job._execute = functools.partial(job_trace._execute, ctx.job._execute)  # type: ignore[method-assign]
        if ctx.job.output_callback is not None:
            ctx.job.output_callback = functools.partial(job_trace._output_callback, ctx.job.output_callback)
        job_trace._log_undeclared_streams(trace_dir, logs_dir / ctx.name)
        return job_trace

    def _log_undeclared_streams(self, trace_dir: Path, logs: Path) -> None:
        """Write the streams the tool does not declare to `trace_dir/logs/stdout.log` and `stderr.log`, not to
        cwltool's stderr, where those of parallel jobs mix; recorded relative to `trace_dir`, so a trace and its logs
        can be moved together. cwltool gets the absolute path, so it writes there (creating the directory) and copies
        nothing into the output directory, where an output glob could pick it up."""
        if self.ctx.job.stdout is None:
            self.stdout_log = str(logs / "stdout.log")
            self.ctx.job.stdout = str(trace_dir / self.stdout_log)
        if self.ctx.job.stderr is None:
            self.stderr_log = str(logs / "stderr.log")
            self.ctx.job.stderr = str(trace_dir / self.stderr_log)

    # ---- the wrappers of cwltool's methods
    def _run(self, run: Callable[..., None], *args: Any, **kwargs: Any) -> None:
        inputs = job_inputs(self.ctx)  # before staging
        with self.ctx.timed("job") as record:
            try:
                run(*args, **kwargs)
            finally:
                record.update(
                    asdict(self.measured),
                    status=self.status,
                    stdout=self.stdout_log,
                    stderr=self.stderr_log,
                    inputs=inputs,
                )

    def _execute(self, execute: Callable[..., None], runtime: Any, env: Any, context: Any, monitor: Any = None) -> None:
        """`runtime` is what cwltool puts in front of the command (the container's command line, if any)."""
        if self.memory_sampler:
            runtime = [*self.memory_sampler.command_prefix, *runtime]
        execute(runtime, env, context, functools.partial(self._monitor, monitor))

    def _monitor(
        self, cwltool_monitor: Callable[[subprocess.Popen[str]], None] | None, sproc: subprocess.Popen[str]
    ) -> None:
        t_start = now_ns()
        try:
            # Where we sample, cwltool's monitor (if any) would only sample memory again, once a second across all
            # of the host's processes. Without, it is Docker's or Podman's: `stats`, and removing the cidfile.
            if self.memory_sampler:
                self.measured.peak_memory_bytes = self.memory_sampler.wait(sproc)
            else:
                if cwltool_monitor is not None:
                    cwltool_monitor(sproc)
                sproc.wait()
        finally:
            self.measured.command_ms = duration_ms(t_start, now_ns())
            self.measured.exit_code = sproc.returncode
            self.ctx.measured = self.measured  # complete: from here on (after_job) the extensions see it
        if self.measured.peak_memory_bytes is not None:  # the line cwltool's monitor logs
            _logger.info(
                "[job %s] Max memory used: %iMiB", self.ctx.name, round(self.measured.peak_memory_bytes / 2**20)
            )

    def _output_callback(self, callback: Callable[..., Any], outputs: Any, status: str) -> Any:
        self.status = status
        return callback(outputs, status)
