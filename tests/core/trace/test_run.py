"""RunTrace: the `run` record."""

import os
import platform
from importlib.metadata import version

from sos_cwl.core.trace import RunTrace


def test_the_run_record_describes_the_environment():
    run = RunTrace.collect([], arguments={"mode": "basic"})
    assert run.versions["cwltool"] == version("cwltool")
    assert run.extensions == [] and run.arguments == {"mode": "basic"}
    assert run.host == platform.node() and run.cpu_count == os.cpu_count()
