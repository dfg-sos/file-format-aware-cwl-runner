"""cwltool integration: a CommandLineTool that calls the extensions' hooks around each job.

    Runtime                         one run: extensions, trace
      .make_tool                    cwltool's tool factory -> ExtensibleCommandLineTool, `on_tool`
    ExtensibleCommandLineTool.job   per job: a `JobRun` (job.py): `before_job`, `after_job`, with --trace the
                                    `job` record

See docs/cwltool-hook-points.md for why these hook points (and no fork of cwltool) suffice.
"""

from __future__ import annotations

from collections.abc import Generator, Sequence
from dataclasses import dataclass
from typing import Any

from cwltool.command_line_tool import CommandLineTool
from cwltool.context import LoadingContext, RuntimeContext
from cwltool.job import JobBase
from cwltool.process import shortname
from cwltool.workflow import default_make_tool

from .extension import Extension
from .job import JobRun
from .trace import TraceWriter


@dataclass
class Runtime:
    """Shared state for one cwltool run."""

    extensions: Sequence[Extension]
    trace: TraceWriter

    # ---- set up by the runner
    def make_tool(self, toolpath_object: Any, loadingContext: LoadingContext) -> Any:
        """For `LoadingContext.construct_tool_object`: our CommandLineTool, everything else as cwltool does."""
        if toolpath_object.get("class") == "CommandLineTool":
            tool = ExtensibleCommandLineTool(toolpath_object, loadingContext)
            tool.runtime = self
            for ext in self.extensions:
                ext.on_tool(tool)
            return tool
        return default_make_tool(toolpath_object, loadingContext)

    # ---- per job, called by ExtensibleCommandLineTool
    @property
    def active_extensions(self) -> list[Extension]:
        """Those that get the job hooks; asked per job, as an extension may become active while loading tools."""
        return [e for e in self.extensions if e.active]


class ExtensibleCommandLineTool(CommandLineTool):
    runtime: Runtime  # set by Runtime.make_tool

    def job(
        self,
        job_order: Any,
        output_callbacks: Any,
        runtimeContext: RuntimeContext,
    ) -> Generator[Any, None, None]:
        step = runtimeContext.name or shortname(self.tool["id"])
        for j in super().job(job_order, output_callbacks, runtimeContext):
            if not isinstance(j, JobBase):
                if j is not None:  # CallbackJob: cache hit, nothing is executed or checked
                    self.runtime.trace.write("cached", step=step)
                yield j
                continue
            # Without --trace and active extensions nothing is attached: the job runs as in plain cwltool.
            run = JobRun(self, j, step, self.runtime.trace)
            if self.runtime.trace.enabled:  # also for the plain-cwltool baseline
                run.attach_tracing(runtimeContext)
            extensions = self.runtime.active_extensions
            if extensions:
                if run.call_before_job_hooks(extensions).failed:
                    # Same outcome as a failed command: the step ends permanentFail and the
                    # workflow continues with whatever does not depend on it.
                    j.output_callback({}, "permanentFail")
                    continue
                run.attach_after_job_hooks(extensions)
            yield j
