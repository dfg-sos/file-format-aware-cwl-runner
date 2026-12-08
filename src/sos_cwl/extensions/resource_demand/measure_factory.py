"""How each complexity variable of a tool is measured at run time: chosen once per tool."""

from __future__ import annotations

from dataclasses import dataclass

from rdflib import Graph, URIRef

from .annotations import Variable
from .measures import AggregatedMeasure, Aggregation, DirectMeasure, Measure
from .probes import ProbedMeasure, Prober
from .vocabulary import RD


@dataclass(frozen=True)
class MeasureFactory:
    """Chooses the measure of each variable of one tool."""

    prober: Prober | None  # with --resource-demand-probes
    vocabulary: Graph | None  # the domain vocabularies of the tool's $schemas

    def create(self, var: Variable) -> Measure | None:
        """None if the variable cannot be measured."""
        if var.measure in DirectMeasure:
            direct = DirectMeasure(var.measure)
            return self._of_each_element(var, direct) if direct.per_element else direct
        if var.probe:  # a derived measure
            return self._probed(var.probe, var.port.type)
        return self._of_each_element(var, self._probed(self._default_probe(var.measure), "File"))  # a domain measure

    def _of_each_element(self, var: Variable, measure: Measure | None) -> Measure | None:
        """A measure of one value; on an array, taken from each element and aggregated."""
        if measure is None or var.port.kind != "array":
            return measure
        if var.aggregation in Aggregation:
            return AggregatedMeasure(measure, Aggregation(var.aggregation))
        default = Aggregation.default(var.measure, self.vocabulary)
        return AggregatedMeasure(measure, default) if default else None

    def _default_probe(self, measure: str) -> str | None:
        probe = self.vocabulary.value(URIRef(measure), RD.defaultProbe) if self.vocabulary is not None else None
        return str(probe) if probe is not None else None

    def _probed(self, probe_iri: str | None, value_type: str) -> ProbedMeasure | None:
        return ProbedMeasure(self.prober, probe_iri, value_type) if self.prober and probe_iri else None
