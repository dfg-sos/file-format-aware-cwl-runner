"""Probes: CWL tools that take a measure of an input: a derived measure's (rd:DerivedMeasure) of the whole input,
a domain measure's (its rd:defaultProbe) of one File.

Contract: a CommandLineTool with exactly one input, of the type it is given (the annotated input's, or File), and
exactly one output, a number (int, long, float or double).

Design time, `Probe.load`: load a probe (a released one from the cache) and report where it breaks the contract.
Run time, `Prober`: run a probe on a job's input value with cwltool's own Python API, so the probe
gets staging and containers like any step. It never fails the job: a broken or failing probe gives
no value and an error.
"""

from __future__ import annotations

import json
import tempfile
import time
from dataclasses import dataclass

from cwltool.context import RuntimeContext
from cwltool.factory import Callable as CwlCallable
from cwltool.factory import Factory
from cwltool.process import Process, shortname

from sos_cwl.core import cwl_helpers
from sos_cwl.core.cache import cached, is_release
from sos_cwl.core.cwl_helpers import CWLPortType

from .annotations import Port
from .measures import Measure, Measurement, Number, as_number

NUMBERS = ("int", "long", "float", "double")


class ProbeError(Exception):
    """A probe cannot be loaded or breaks the contract."""


@dataclass(frozen=True)
class Probe:
    process: Process
    input: str  # short name of its one input
    output: str  # short name of its one numeric output

    @classmethod
    def load(cls, iri: str, value_type: str) -> Probe:
        """The probe for a value of the given type (`File`, `File[]`, ...); ProbeError names every broken rule."""
        try:
            process = cwl_helpers.load(cached(iri) if is_release(iri) else iri)
        except Exception as exc:  # cwltool raises several types for missing or invalid documents
            raise ProbeError(f"probe {shortname(iri)} cannot be loaded: {exc}") from exc
        tool = process.tool
        problems = []
        if tool.get("class") != "CommandLineTool":
            problems.append(f"is a {tool.get('class')}, not a CommandLineTool")
        inputs, outputs = tool["inputs"], tool["outputs"]
        if len(inputs) != 1:
            problems.append(f"needs exactly one input, has {len(inputs)}")
        elif (given := Port.from_param(inputs[0]).type) != value_type:
            problems.append(f"input is {given}, but it is run on {value_type}")
        if len(outputs) != 1:
            problems.append(f"needs exactly one output, has {len(outputs)}")
        elif (kind := Port.from_param(outputs[0]).kind) not in NUMBERS:
            problems.append(f"output must be a number ({', '.join(NUMBERS)}), is {kind}")
        if problems:
            raise ProbeError(f"probe {shortname(iri)}: " + "; ".join(problems))
        return cls(process, shortname(inputs[0]["id"]), shortname(outputs[0]["id"]))


class Prober:
    """Runs the probes of one cwltool run: each probe is loaded once, each input value probed once.

    The probes run with the run's settings (containers, cache, ...), but their outputs go to a temporary
    directory, never into the run's --outdir.
    """

    def __init__(self, runtime_context: RuntimeContext):
        self._outdir = tempfile.TemporaryDirectory(prefix="sos-cwl-probes-")  # instead of the run's --outdir
        context = runtime_context.copy()
        context.outdir = self._outdir.name
        self._cwl_factory = Factory(runtime_context=context)  # runs a probe like a step, with the run's settings
        self._loaded_probes: dict[str, Probe] = {}  # by IRI
        self._measurements: dict[tuple[str, str], Measurement] = {}  # by (probe IRI, unstaged value as JSON)

    def close(self) -> None:
        self._outdir.cleanup()

    def measure(self, probe_iri: str, value_type: str, value: CWLPortType) -> Measurement:
        """The probe's value for an input value; None for null (an optional input without a value)."""
        if value is None:
            return Measurement(None)
        unstaged = cwl_helpers.unstaged(value)  # the probe stages the files itself; the same file is the same value
        key = (probe_iri, json.dumps(unstaged, sort_keys=True, default=str))
        if key not in self._measurements:
            start = time.perf_counter()
            try:
                result, error = self._call(probe_iri, value_type, unstaged), None
            except ProbeError as exc:
                result, error = None, str(exc)
            self._measurements[key] = Measurement(result, (time.perf_counter() - start) * 1000, error)
        return self._measurements[key]

    def _call(self, probe_iri: str, value_type: str, value: CWLPortType) -> Number:
        """Run the probe on an unstaged value."""
        if probe_iri not in self._loaded_probes:
            self._loaded_probes[probe_iri] = Probe.load(probe_iri, value_type)  # a broken one raises for every value
        probe = self._loaded_probes[probe_iri]
        try:
            out = CwlCallable(probe.process, self._cwl_factory)(**{probe.input: value})
        except Exception as exc:  # whatever went wrong, the job goes on without the value
            raise ProbeError(f"probe {shortname(probe_iri)} failed: {exc}") from exc
        result = out.get(probe.output) if isinstance(out, dict) else None
        if (number := as_number(result)) is None:
            raise ProbeError(f"probe {shortname(probe_iri)} returned {result!r}, not a number")
        return number


@dataclass(frozen=True)
class ProbedMeasure(Measure):
    """A measure taken by running a probe, with the shared Prober."""

    prober: Prober
    probe_iri: str
    value_type: str  # CWL type of the value it runs on: the annotated input's, or File for one File of an array

    def take(self, value: CWLPortType) -> Measurement:
        return self.prober.measure(self.probe_iri, self.value_type, value)
