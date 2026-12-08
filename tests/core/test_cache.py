"""The download cache of released files."""

from __future__ import annotations

import httpx
import pytest
import respx

from sos_cwl.core.cache import cached, is_release

RELEASE = "https://example.org/probes/v0.1.0/eo/band-count.cwl"


@pytest.mark.parametrize(
    ("url", "released"),
    [
        (RELEASE, True),
        ("https://example.org/releases/resource-demand/1.5.0/resource-demand.owl", True),
        ("https://example.org/probes/main/eo/band-count.cwl", False),
        ("file:///probes/v0.1.0/band-count.cwl", False),
    ],
)
def test_a_release_has_a_version_folder(url, released):
    assert is_release(url) is released


def test_a_release_is_downloaded_once(tmp_path, monkeypatch):
    monkeypatch.setenv("SOS_CWL_CACHE", str(tmp_path))
    with respx.mock:
        route = respx.get(RELEASE).mock(return_value=httpx.Response(200, content=b"cwl"))
        assert cached(RELEASE) == cached(RELEASE) == tmp_path / "example.org/probes/v0.1.0/eo/band-count.cwl"
    assert route.call_count == 1
    assert cached(RELEASE).read_bytes() == b"cwl"
