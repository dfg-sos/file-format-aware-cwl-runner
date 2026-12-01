# SOS CWL Runner
Unmodified [cwltool](https://github.com/common-workflow-language/cwltool) with the CWL extensions of
the DFG project SOS. A small **core** hooks into cwltool; **extensions** use the hooks.

| Extension | Design time (`sos-cwl-lint`) | Run time (`sos-cwl-runner`) | Docs |
|---|---|---|---|
| `format-validation` | connected ports have compatible formats | validate the real files of each step with the [SOS File Format Service](https://github.com/dfg-sos/file-format-service) | [format-validation.md](docs/extensions/format-validation.md) |
| `resource-demand` | parametric dependency annotations are valid; shown as Big O | log the annotated demand and the measured inputs of each job | [resource-demand.md](docs/extensions/resource-demand.md) |

The extension fields (`sos:expectedCRS`, `rd:complexityVariables`, `rd:ramDemand`, ...) and the
vocabularies they refer to are defined at [dfg-sos.github.io/ontologies](https://dfg-sos.github.io/ontologies/).

Pinned versions: cwltool 3.3.20260925135507, cwl-utils 0.45 (see `pyproject.toml` / `uv.lock`).

## Use
```sh
uv sync
uv run sos-cwl-runner [cwltool flags] [extension flags] workflow.cwl job.yml
uv run sos-cwl-lint [--extension NAME] [--strict] documents.cwl...
```
- `sos-cwl-runner` accepts every cwltool flag, plus each extension's flags (`--format-...`,
  `--resource-demand`). `uv run sos-cwl-runner --help` lists them by extension.
- `sos-cwl-lint` runs the design-time checks of all extensions, or of those given with `--extension`.
  Exit code 1 on errors (`--strict`: also on warnings).

Without any extension flags `sos-cwl-runner` behaves like plain cwltool.

### Run trace
`--trace FILE.jsonl` appends a trace of the run, for analysing it afterwards: one JSON object per line,
each with `record` and `run_id` (`--run-id`, default random). Records of one run join on `run_id`, `step`
(the workflow step id) and `job` (cwltool's unique job name, `_2`, `_3`… for scatter elements).
The core writes:

| `record` | Fields |
|---|---|
| `run` | wall_time, versions (cwltool, cwl-utils, schema-salad, and each extension's distribution with its requirements), python, host, platform, machine, processor, cpu_count, extensions, arguments (the core's and every extension's, not cwltool's) |
| `job` | step, job, t_start, t_end (ns, monotonic), duration_ms: the whole job as cwltool runs it (staging, for containers image pull and start-up, the command, collecting outputs including the `after_job` hooks; `before_job` hooks run before it); exit_code (of the command; `null` if none ran, negative if killed by that signal), status (cwltool's: `success`, `permanentFail`, ...), command_ms (from starting the command to its exit, container start-up included), peak_memory_bytes (see below; `null` if not sampled) |
| `hook` | extension, hook (`before_job`/`after_job`), step, job, failed, t_start, t_end, duration_ms: one extension hook for one job |
| `cached` | step (a `--cachedir` hit; no hooks run) |

The extensions add their own observations (`check`, `skip`; `demand`), see their docs.

`peak_memory_bytes` is the peak of the summed resident memory of the command's process tree, sampled every 20 ms:
it covers multi-process tools, misses shorter peaks. Containers of a Docker or Podman daemon are not in that tree;
for them it is `null`.

## Layout
```
src/sos_cwl/core/                           hooks into cwltool, CLIs, run trace; knows no extension
src/sos_cwl/extensions/format_validation/   File Format Service client, runtime validation, format lint
src/sos_cwl/extensions/resource_demand/     annotations, SHACL shapes, Big O, demand records, probes
tests/core/                                 the hooks, with a recording extension
tests/format_validation/                    one folder per extension, with its own fixtures
tests/resource_demand/
docs/cwltool-hook-points.md                 how the core hooks into cwltool (no fork)
```
Each extension imports only `sos_cwl.core`, never another extension, and the core imports no
extension (checked by `tests/core/test_layering.py`). The core finds the extensions through the
entry point group `sos_cwl.extensions` in `pyproject.toml`.

## Writing an extension
Subclass `sos_cwl.core.extension.Extension`, override the hooks you need and register the class
under `[project.entry-points."sos_cwl.extensions"]`:

| Hook | When |
|---|---|
| `add_arguments(group)`, `configure(args)` | building and parsing cwltool's arguments; the core creates the group, titled `title` (or `name`), and records its arguments in the trace; `configure` raises `UsageError` for invalid combinations |
| `on_tool(tool)` | every CommandLineTool cwltool constructs (load time) |
| `before_job(ctx) -> Verdict` | before a job's command; `Verdict.fail(...)` ends the step `permanentFail` without running it |
| `after_job(ctx, outputs) -> Verdict` | after its command ran, with its outputs, or `None` if collecting them failed (e.g. a killed command left none; the step fails anyway); `ctx.measured` holds what was measured of the command (`CommandMeasurement`: exit code, command time, peak memory; `None` without `--trace`, and in `before_job`); `Verdict.fail(...)` fails the step |
| `active` | only active extensions get the job hooks, so an inactive one costs nothing at run time; a job hook that raises fails the step like `Verdict.fail` (logged with its traceback), and the other extensions' hooks still run |
| `close()` | after the run |
| `add_lint_arguments(group)`, `lint(document, args) -> LintResult` | `sos-cwl-lint` |

`ctx` ([`JobContext`](src/sos_cwl/core/extension.py)) gives the step and job name, the bound inputs,
the tool, `measured` (in `after_job`, see above), `resolve(location)` for host paths of staged files and
`record(kind, **fields)` to add an observation of the job to the run trace (a no-op without `--trace`).

## Tests
```sh
uv run pytest                    # all unit tests (format service mocked; integration tests deselected)
uv run pytest tests/core         # the core alone, without any extension
uv run pytest tests/format_validation -m integration   # against a running File Format Service, see format-validation.md
```
The resource-demand tests need no network: they bring the vocabulary releases they use.

## Evaluation
The evaluation of the format extension (fault-injection scenarios, overhead benchmarks on an HPC
node, raw results) lives in the artifact repository
[format-aware-cwl-icsa27-artifact](https://github.com/dfg-sos/format-aware-cwl-icsa27-artifact).
It uses version 0.2.0 of this repository.
