"""The extensions' job hooks: `before_job` right away, `after_job` once cwltool collected the outputs (it replaces
the job's `collect_outputs`; no fork of cwltool, see docs/cwltool-hook-points.md). Both work on the job's
`JobContext`, which the hooks get and their `hook` records go through.

    job.py   JobHooks: the hooks of one job
"""

from .job import Hook, JobHooks

__all__ = ["Hook", "JobHooks"]
