"""The `run` record: what a run was started with, and where. The runner writes it first."""

from __future__ import annotations

import os
import platform
import time
from collections.abc import Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, entry_points, version
from typing import TYPE_CHECKING, Any

from packaging.requirements import Requirement

from ..extension import EXTENSION_ENTRY_POINTS

if TYPE_CHECKING:
    from ..extension import Extension

# The core's own dependencies; each extension's distribution and its requirements are added by `RunTrace.collect`.
CORE_PACKAGES = ("cwltool", "cwl-utils", "schema-salad")


@dataclass(frozen=True)
class RunTrace:
    """What a run was started with, and where; written to the `run` record."""

    versions: dict[str, str | None]  # distribution -> version (None if not installed)
    extensions: list[str]
    arguments: dict[str, Any]  # every recorded argument destination -> its parsed value
    wall_time: float
    python: str
    host: str
    platform: str
    machine: str
    processor: str
    cpu_count: int | None

    @classmethod
    def collect(cls, extensions: Sequence[Extension], arguments: dict[str, Any]) -> RunTrace:
        """This run, with the versions of the core's packages, every extension's distribution and its
        requirements."""
        names = list(CORE_PACKAGES)
        classes = {type(ext) for ext in extensions}
        for ep in entry_points(group=EXTENSION_ENTRY_POINTS):
            if ep.dist is not None and ep.load() in classes:
                names.append(ep.dist.name)
                requirements = [Requirement(r) for r in ep.dist.requires or []]
                names += [r.name for r in requirements if r.marker is None or r.marker.evaluate({"extra": ""})]
        versions: dict[str, str | None] = {}
        for name in dict.fromkeys(names):  # deduplicated, in order
            try:
                versions[name] = version(name)
            except PackageNotFoundError:
                versions[name] = None
        return cls(
            versions=versions,
            extensions=[ext.name for ext in extensions],
            arguments=arguments,
            wall_time=time.time(),
            python=platform.python_version(),
            host=platform.node(),
            platform=platform.platform(),
            machine=platform.machine(),
            processor=platform.processor(),
            cpu_count=os.cpu_count(),
        )
