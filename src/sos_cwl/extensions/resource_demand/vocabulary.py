"""The vocabularies an annotation is checked against: resource demand (rd:) and the document's domain vocabularies.

rd: is a fixed release (`--resource-demand-vocabulary`, default RD_VERSION), downloaded once into the user's cache,
with its SHACL shapes, the rules of an annotation, next to it. Domain vocabularies (file formats, domain measures
such as eo:PixelCount) are the document's own `$schemas`, which cwltool loads for its format checks anyway.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from functools import cache
from typing import TYPE_CHECKING
from urllib.parse import urljoin

import httpx
from rdflib import Graph, Namespace, URIRef

from sos_cwl.core.cache import cached, is_release

if TYPE_CHECKING:  # annotations imports RD from here
    from .annotations import Factor, Term

BASE = "https://dfg-sos.github.io/ontologies/"
RD = Namespace(BASE + "resource-demand#")
CWL = Namespace("https://w3id.org/cwl/cwl#")

RD_VERSION = "1.7.0"  # rd:Aggregation (1.5.0), rd:Polynomial (1.6.0), shapes (1.7.0)
SHAPES = "resource-demand-shapes.ttl"  # next to the vocabulary


class VocabularyError(Exception):
    """The rd vocabulary or its shapes cannot be loaded."""


def release_url(version: str) -> str:
    return f"{BASE}releases/resource-demand/{version}/resource-demand.owl"


@cache
def rd_graph(source: str = RD_VERSION) -> Graph:
    """The rd vocabulary: a release version (downloaded once, then read from the cache), or the URL or path of an
    unreleased file (read every time)."""
    return _parse(source, _url(source))


@cache
def rd_shapes(source: str = RD_VERSION) -> Graph:
    """The SHACL shapes of the rd vocabulary, from the same folder."""
    return _parse(source, urljoin(_url(source), SHAPES))


def _url(source: str) -> str:
    return release_url(source) if re.fullmatch(r"\d+\.\d+\.\d+", source) else source


def _parse(source: str, url: str) -> Graph:
    graph = Graph()
    try:
        graph.parse(cached(url) if is_release(url) else url)
    except (OSError, httpx.HTTPError, ValueError) as exc:
        raise VocabularyError(f"cannot load the resource demand vocabulary {source}: {exc}") from exc
    return graph


class Vocabulary:
    """rd merged with the domain vocabularies, with the lookups the annotation needs, and the shapes of rd."""

    def __init__(
        self, rd: Graph, shapes: Graph, domain: Iterable[Graph] = (), prefixes: Mapping[str, str] | None = None
    ) -> None:
        self.shapes = shapes
        self.graph = Graph()
        self.graph += rd
        for graph in domain:
            self.graph += graph
        self.prefixes = {"rd": str(RD), **(prefixes or {})}  # for display: `eo:PixelCount`
        for prefix, ns in self.prefixes.items():
            self.graph.bind(prefix, ns)

    @classmethod
    def load(
        cls, rd: str = RD_VERSION, domain: Iterable[Graph] = (), prefixes: Mapping[str, str] | None = None
    ) -> Vocabulary:
        """rd and its shapes from a release version, or the URL or path of an unreleased file."""
        return cls(rd_graph(rd), rd_shapes(rd), domain, prefixes)

    def big_o(self, terms: Iterable[Term]) -> str:
        """A demand in Big O notation, e.g. `O(n + d^2)`, from the rd:bigO of its complexity classes.

        Terms are summed; a demand without terms is constant, and so is a constant next to growing terms."""
        texts = list(dict.fromkeys(self._term_text(t) for t in terms))
        if len(texts) > 1:
            texts = [t for t in texts if t != "1"]
        return "O(" + " + ".join(texts or ["1"]) + ")"

    def _term_text(self, term: Term) -> str:
        """Factors are multiplied; constant factors are dropped."""
        parts = [p for p in map(self._factor_text, term) if p != "1"] or ["1"]
        if len(parts) == 1:
            return parts[0]
        return " · ".join(f"({p})" if " " in p and "log" not in p else p for p in parts)

    def _factor_text(self, factor: Factor) -> str:
        """`rd:Linearithmic` on `area` -> `area log area` (the vocabulary's `O(n log n)` with n replaced).

        rd:Exponential's `O(2^n)` is for the default base: a factor with base 4 gives `4^d`. rd:Polynomial's
        `O(n^k)` takes the factor's exponent."""
        value = self.graph.value(URIRef(factor.complexity), RD.bigO)
        inner = str(value or "O(?)").removeprefix("O(").removesuffix(")")
        if factor.base is not None and inner.startswith("2^"):
            inner = f"{self._number(factor.base)}^{inner.removeprefix('2^')}"
        if factor.exponent is not None:
            inner = re.sub(r"\bk\b", self._number(factor.exponent), inner)
        return re.sub(r"\bn\b", factor.variable, inner)

    @staticmethod
    def _number(value: object) -> str:
        """`4.0` as `4`; anything else as written."""
        return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)

    def qname(self, iri: str) -> str:
        """`eo:PixelCount` for a namespace of the document, else the IRI itself."""
        for prefix, ns in self.prefixes.items():
            if iri.startswith(ns):
                return f"{prefix}:{iri[len(ns) :]}"
        return iri
