"""Loading the resource demand vocabulary, and Big O rendering."""

from __future__ import annotations

import pytest
from rdflib import OWL, SH, URIRef

from sos_cwl.extensions.resource_demand import Factor
from sos_cwl.extensions.resource_demand.vocabulary import (
    BASE,
    RD,
    RD_VERSION,
    VocabularyError,
    rd_graph,
    rd_shapes,
    release_url,
)

from .conftest import RD_OWL


def test_default_is_the_cached_release():
    graph = rd_graph()
    assert str(graph.value(URIRef(BASE + "resource-demand"), OWL.versionIRI)) == release_url(RD_VERSION)
    assert (RD.Linear, RD.bigO, None) in graph


def test_an_unreleased_vocabulary_by_path():
    assert (RD.Linear, RD.bigO, None) in rd_graph(str(RD_OWL))


def test_the_shapes_of_a_release_and_of_an_unreleased_vocabulary():
    shape = (None, SH.targetObjectsOf, RD.complexityVariables)
    assert shape in rd_shapes()
    assert shape in rd_shapes(str(RD_OWL))  # next to the file


def test_a_missing_vocabulary_is_a_vocabulary_error(tmp_path):
    with pytest.raises(VocabularyError, match="cannot load the resource demand vocabulary"):
        rd_graph(str(tmp_path / "missing.owl"))


def F(variable: str, complexity: str, **fields: object) -> Factor:  # noqa: N802
    return Factor(variable, str(RD[complexity]), fields)


@pytest.mark.parametrize(
    ("terms", "expected"),
    [
        ([], "O(1)"),
        ([(())], "O(1)"),
        ([((F("n", "Linear"),))], "O(n)"),
        ([((F("n", "Linear"),)), (())], "O(n)"),
        ([((F("n", "Linear"), F("d", "Quadratic")))], "O(n · d^2)"),
        ([((F("n", "Linear"),)), ((F("d", "Linearithmic"),))], "O(n + d log d)"),
        ([((F("area", "Logarithmic"),))], "O(log area)"),
        ([((F("n", "Constant"), F("d", "Linear")))], "O(d)"),
        ([((F("n", "Linear"),)), ((F("n", "Linear"),))], "O(n)"),
        ([((F("d", "Exponential"),))], "O(2^d)"),
        ([((F("d", "Exponential", base=4),))], "O(4^d)"),
        ([((F("d", "Exponential", base=4.0),))], "O(4^d)"),
        ([((F("d", "Exponential", base=1.5),))], "O(1.5^d)"),
        ([((F("f", "Linear"),)), ((F("d", "Exponential", base=4),))], "O(f + 4^d)"),
        ([((F("n", "Polynomial", exponent=1.5),))], "O(n^1.5)"),
        ([((F("n", "Polynomial", exponent=2.0), F("k", "Linear")))], "O(n^2 · k)"),
    ],
)
def test_big_o(vocabulary, terms, expected):
    assert vocabulary.big_o(terms) == expected
