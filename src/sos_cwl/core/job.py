"""One cwltool job as the core runs it: the extensions' job hooks and, with --trace, its `job` record.

`JobRun` calls the `before_job` hooks right away; the rest replaces methods of cwltool's job object (no fork of
cwltool, see docs/cwltool-hook-points.md):

    attach_tracing()           run              the whole job: the `job` record
                               _execute         its monitor_function gets the command's process: exit code, command
                                                time, peak memory (`CommandMeasurement`); replaces cwltool's memory
                                                monitor where it samples
                               output_callback  cwltool's status
    attach_after_job_hooks()   collect_outputs  after the command: the `after_job` hooks
"""

from __future__ import annotations

import functools
import logging
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from cwltool.context import RuntimeContext
from cwltool.docker import DockerCommandLineJob
from cwltool.errors import WorkflowException

from .extension import CommandMeasurement, Extension, JobContext, Verdict
from .memory import MemorySampler
from .trace import TraceWriter, duration_ms, now_ns

if TYPE_CHECKING:
    from cwltool.command_line_tool import CommandLineTool
    from cwltool.job import JobBase

_logger = logging.getLogger("cwltool")


class Hook(StrEnum):
    """The per-job hooks of `Extension`, by method name (also the `hook` field of `hook` records)."""

    BEFORE_JOB = "before_job"
    AFTER_JOB = "after_job"


@dataclass
class JobRun:
    """One cwltool job; the caller decides what to attach: `attach_tracing`, `attach_after_job_hooks`."""

    tool: CommandLineTool
    job: JobBase
    step: str  # workflow step id (or the tool's id when run directly)
    trace: TraceWriter
    ctx: JobContext = field(init=False)  # what the extensions' hooks see of the job
    measured: CommandMeasurement | None = None  # set by `attach_tracing`; complete once the command exited
    status: str | None = None  # cwltool's processStatus (success, permanentFail, ...), with `attach_tracing`
    sample_memory: bool = False

    def __post_init__(self) -> None:
        self.ctx = JobContext(self.tool, self.job, self.step, self.trace)

    def call_before_job_hooks(self, extensions: Sequence[Extension]) -> Verdict:
        """Before the job is run; failed if any failed, for all their reasons."""
        return self._call_hooks(Hook.BEFORE_JOB, extensions)

    def attach_tracing(self, runtime_context: RuntimeContext) -> None:
        """Measure the job and write its `job` record when it ends. Memory is sampled if the command's processes
        descend from the one cwltool starts: not so for the containers of a Docker or Podman daemon; udocker runs
        them as children."""
        self.measured = CommandMeasurement()
        self.sample_memory = not isinstance(self.job, DockerCommandLineJob) or bool(
            runtime_context.user_space_docker_cmd
        )
        self.job.run = functools.partial(self._run, self.job.run)  # type: ignore[method-assign]
        self.job._execute = functools.partial(self._execute, self.job._execute)  # type: ignore[method-assign]
        if self.job.output_callback is not None:
            self.job.output_callback = functools.partial(self._output_callback, self.job.output_callback)

    def attach_after_job_hooks(self, extensions: Sequence[Extension]) -> None:
        """Call each extension's `after_job` once cwltool collected the outputs."""
        self.job.collect_outputs = functools.partial(  # type: ignore[method-assign]
            self._collect_outputs, extensions, self.job.collect_outputs
        )

    def _call_hooks(self, hook: Hook, extensions: Sequence[Extension], *args: Any) -> Verdict:
        """Call `hook` of each extension (a `hook` record each); failed if any failed, for all their reasons. A hook
        that raises fails too, and the other hooks still run."""
        verdicts = []
        for ext in extensions:
            with self.trace.timed("hook", extension=ext.name, hook=hook, step=self.step, job=self.job.name) as rec:
                try:
                    verdict = getattr(ext, hook)(self.ctx, *args)
                except Exception as exc:
                    _logger.exception("[%s] %s of step %s raised", ext.name, hook, self.step)
                    verdict = Verdict.fail(f"{ext.name}: {hook} raised {exc!r}")
                rec["failed"] = verdict.failed
            verdicts.append(verdict)
        failed = [v for v in verdicts if v.failed]
        return Verdict(bool(failed), tuple(reason for v in failed for reason in v.reasons))

    # ---- the wrappers of cwltool's methods
    def _run(self, run: Callable[..., None], *args: Any, **kwargs: Any) -> None:
        assert self.measured is not None  # wrapped by `attach_tracing`
        with self.trace.timed("job", step=self.step, job=self.job.name) as record:
            try:
                run(*args, **kwargs)
            finally:
                record.update(asdict(self.measured), status=self.status)

    def _execute(self, execute: Callable[..., None], runtime: Any, env: Any, context: Any, monitor: Any = None) -> None:
        execute(runtime, env, context, functools.partial(self._monitor, monitor))

    def _monitor(
        self, cwltool_monitor: Callable[[subprocess.Popen[str]], None] | None, sproc: subprocess.Popen[str]
    ) -> None:
        assert self.measured is not None  # wrapped by `attach_tracing`
        t_start = now_ns()
        sampler = MemorySampler(sproc.pid) if self.sample_memory else None
        try:
            # Where we sample, cwltool's monitor (if any) would only sample memory again, once a second across all
            # of the host's processes. Without, it is Docker's or Podman's: `stats`, and removing the cidfile.
            if cwltool_monitor is not None and not sampler:
                cwltool_monitor(sproc)
            sproc.wait()
        finally:
            self.measured.command_ms = duration_ms(t_start, now_ns())
            self.measured.exit_code = sproc.returncode
            if sampler:
                self.measured.peak_memory_bytes = sampler.stop()
        if self.measured.peak_memory_bytes is not None:  # the line cwltool's monitor logs
            _logger.info(
                "[job %s] Max memory used: %iMiB", self.job.name, round(self.measured.peak_memory_bytes / 2**20)
            )

    def _collect_outputs(
        self, extensions: Sequence[Extension], collect: Callable[[str, int], Any], outdir: str, rcode: int
    ) -> Any:
        """Collect as cwltool does, then call each `after_job`; with None if collecting failed (e.g. outputs missing
        after the command was killed), then raise that error (a hook that raises does not replace it). `_execute`
        calls this after the command exited, so the measurement is complete: from here on the extensions see it."""
        self.ctx.measured = self.measured
        try:
            outputs = collect(outdir, rcode)
        except Exception:
            self._call_hooks(Hook.AFTER_JOB, extensions, None)  # the step fails anyway: no verdict needed
            raise
        verdict = self._call_hooks(Hook.AFTER_JOB, extensions, outputs)
        if verdict.failed:  # raised inside JobBase._execute -> the job ends permanentFail with this message
            raise WorkflowException("\n".join(verdict.reasons))
        return outputs

    def _output_callback(self, callback: Callable[..., Any], outputs: Any, status: str) -> Any:
        self.status = status
        return callback(outputs, status)
