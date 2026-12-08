"""The values of a job's complexity variables, taken at run time.

`rd:Value` and `rd:ArrayLength` are taken from the whole CWL value, a derived measure (`rd:DerivedMeasure`) by
running its probe on the whole value (`probes.py`). Every other measure is taken from each File: `rd:FileSize` from
the CWL value, a domain measure (`eo:PixelCount`, ...) by running the `rd:defaultProbe` its vocabulary names. On an
array of Files, an `Aggregation` combines the values of the Files.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, cast

from cwl_utils.types import CWLFileType
from rdflib import Graph, URIRef

from sos_cwl.core.cwl_helpers import CWLPortType

from .vocabulary import RD

Number = int | float


def as_number(value: object) -> Number | None:
    """The value if it is a number (booleans are not)."""
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def as_file(value: CWLPortType) -> CWLFileType | None:
    """The value if it is a File."""
    return cast(CWLFileType, value) if isinstance(value, Mapping) and value.get("class") == "File" else None


class Aggregation(StrEnum):
    """How the values of a measure over the Files of an array are combined."""

    SUM = str(RD.Sum)
    MAX = str(RD.Max)
    MEAN = str(RD.Mean)
    MEDIAN = str(RD.Median)

    @classmethod
    def default(cls, measure: str, vocabulary: Graph | None) -> Aggregation | None:
        """The measure's rd:defaultAggregation; rd:FileSize's from the code (rd is not loaded at run time)."""
        if measure == DirectMeasure.FILE_SIZE:
            return cls.SUM
        default = vocabulary.value(URIRef(measure), RD.defaultAggregation) if vocabulary is not None else None
        return cls(str(default)) if str(default) in cls else None

    def __call__(self, values: list[Number]) -> Number:
        """0 for no values."""
        if not values:
            return 0
        match self:
            case Aggregation.SUM:
                return sum(values)
            case Aggregation.MAX:
                return max(values)
            case Aggregation.MEAN:
                return statistics.fmean(values)
            case Aggregation.MEDIAN:
                return statistics.median(values)


@dataclass(frozen=True)
class Measurement:
    value: Number | None
    probe_ms: float | None = None  # only when a probe ran
    error: str | None = None

    @classmethod
    def combined(cls, parts: list[Measurement], aggregation: Aggregation) -> Measurement:
        """None if a part is missing; the probes' times added up, their errors joined."""
        values = [p.value for p in parts if p.value is not None]
        durations = [p.probe_ms for p in parts if p.probe_ms is not None]
        errors = dict.fromkeys(p.error for p in parts if p.error)
        return cls(
            aggregation(values) if len(values) == len(parts) else None,
            sum(durations) if durations else None,
            "; ".join(errors) or None,
        )

    def as_record(self) -> dict[str, Any]:
        """The measurement in a `demand` record: `probe_ms` and `error` only when there are."""
        return {k: v for k, v in asdict(self).items() if k == "value" or v is not None}


class Measure:
    """A quantity taken from a job's input value, or from one element of it."""

    def take(self, value: CWLPortType) -> Measurement:
        raise NotImplementedError


class DirectMeasure(Measure, StrEnum):
    """Measures that need nothing but the CWL value."""

    VALUE = str(RD.Value)
    ARRAY_LENGTH = str(RD.ArrayLength)
    FILE_SIZE = str(RD.FileSize)  # of one File

    @property
    def per_element(self) -> bool:
        """Taken from each element of an array (one File), not from the whole value."""
        return self is DirectMeasure.FILE_SIZE

    def take(self, value: CWLPortType) -> Measurement:
        match self:
            case DirectMeasure.VALUE:
                return Measurement(as_number(value))
            case DirectMeasure.ARRAY_LENGTH:
                return Measurement(len(value) if isinstance(value, list) else None)
            case DirectMeasure.FILE_SIZE:
                # bytes of the primary file (without secondaryFiles); cwltool sets `size` on every File
                file = as_file(value)
                return Measurement(as_number(file.get("size")) if file else None)


@dataclass(frozen=True)
class AggregatedMeasure(Measure):
    """One measure taken from every element of an array, its measurements combined: on an array of Files, a
    measure of one File."""

    measure: Measure
    aggregation: Aggregation

    def take(self, value: CWLPortType) -> Measurement:
        if not isinstance(value, list):  # null: an optional array without a value
            return Measurement(None)
        return Measurement.combined([self.measure.take(element) for element in value], self.aggregation)
