"""Released files (vocabularies, probes), downloaded once into the user's cache: a release never changes."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx

VERSION_FOLDER = re.compile(r"/v?\d+\.\d+\.\d+/")


def cache_dir() -> Path:
    """`$SOS_CWL_CACHE`, else `$XDG_CACHE_HOME/sos-cwl` (default `~/.cache/sos-cwl`)."""
    if path := os.environ.get("SOS_CWL_CACHE"):
        return Path(path)
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "sos-cwl"


def is_release(url: str) -> bool:
    """An http(s) URL with a version folder (`/1.5.0/`, `/v0.1.0/`)."""
    return urlsplit(url).scheme in ("http", "https") and VERSION_FOLDER.search(url) is not None


def location(url: str) -> Path:
    """Where the download of a URL is kept."""
    parts = urlsplit(url)
    return cache_dir() / parts.netloc / parts.path.lstrip("/")


def cached(url: str) -> Path:
    """The file of a released URL, downloaded on first use."""
    path = location(url)
    if not path.exists():
        response = httpx.get(url, follow_redirects=True, timeout=30)
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        partial.write_bytes(response.content)
        partial.replace(path)  # atomic: a concurrent run never reads half a file
    return path
