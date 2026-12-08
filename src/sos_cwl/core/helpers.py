"""Helpers for reading CWL, for the extensions and the core: documents (loaded with cwltool outside a run, for
design-time checks; their tools and prefixed names, also at run time) and values (their type, as before staging, the
File objects of job orders and outputs, and where they are)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cwl_utils.types import CWLOutputType
from cwltool.context import LoadingContext
from cwltool.load_tool import load_tool
from cwltool.process import Process
from cwltool.workflow import Workflow, default_make_tool
from schema_salad.ref_resolver import uri_file_path


# ---- documents
def load(path: str | Path) -> Process:
    """Load as cwltool does (`--strict`): namespaced keys expanded, invalid CWL rejected."""
    context = LoadingContext({"strict": True})
    context.construct_tool_object = default_make_tool
    return load_tool(str(Path(path).resolve()) if "://" not in str(path) else str(path), context)


def command_line_tools(process: Process) -> Iterator[Process]:
    """The CommandLineTools of a tool or (nested) workflow, each once."""
    seen: set[str] = set()

    def walk(p: Process) -> Iterator[Process]:
        if isinstance(p, Workflow):
            for step in p.steps:
                yield from walk(step.embedded_tool)
        elif p.tool.get("class") == "CommandLineTool" and p.tool["id"] not in seen:
            seen.add(p.tool["id"])
            yield p

    yield from walk(process)


def namespaces(process: Process) -> dict[str, Any]:
    """$namespaces of the document that defines the tool (also for tools embedded via `run:`)."""
    return dict(process.metadata.get("$namespaces", {}))


def expand(value: Any, namespaces: Mapping[str, str]) -> Any:
    """Expand `prefix:Name` with the document's $namespaces; other values are returned unchanged.

    schema-salad expands namespaced keys but leaves values nested inside extension fields as written,
    so prefixed names there have to be expanded by the extension.
    """
    if isinstance(value, str) and ":" in value and "://" not in value:
        prefix, rest = value.split(":", 1)
        if prefix in namespaces:
            return namespaces[prefix] + rest
    return value


# ---- values
type CWLPortType = CWLOutputType | None  # the value of an input (cwl_utils names it for outputs)


def unstaged(value: CWLPortType) -> CWLPortType:
    """The value as before staging: without the job's `path`/`dirname` of its Files and Directories (inside a
    container, container paths), so they are known by their `location` only."""
    if isinstance(value, list):
        return [unstaged(v) for v in value]
    if isinstance(value, dict):
        staged = ("path", "dirname") if value.get("class") in ("File", "Directory") else ()
        return {k: unstaged(v) for k, v in value.items() if k not in staged}
    return value


def iter_files(value: Any) -> Iterator[Mapping[str, Any]]:
    """Yield every File object in a port value (arrays and records walked recursively).

    secondaryFiles are not yielded on their own; they travel with their primary.
    Directories are skipped.
    """
    if isinstance(value, Mapping):
        cls = value.get("class")
        if cls == "File":
            yield value
        elif cls is None:  # record
            for v in value.values():
                yield from iter_files(v)
    elif isinstance(value, list):
        for v in value:
            yield from iter_files(v)


def default_resolve(location: str) -> str:
    """Map a CWL location to something a client can read: a local path or an http(s) URL."""
    scheme = urlsplit(location).scheme
    if scheme == "file":
        return uri_file_path(location)
    return location  # http(s) or already a path
