# SPDX-License-Identifier: Apache-2.0
"""Measure one scenario: oracle, compile, byte parity, measurements, document.

The order is fixed. The oracle runs first and has to reproduce the
scenario's committed expectation. Each variant is then compiled, sized and
read for its plane map, run once and byte-compared with the oracle, and
only a variant that matches is timed.

A finding is recorded on its variant and never aborts the run.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol

from benchmarks.app_receipts import measure
from benchmarks.app_receipts.dependencies import (
    DependencyError,
    DependencyProvider,
    LockedSiteDirectory,
    NoDependencies,
    PreparedDependencies,
)
from benchmarks.app_receipts.execute import Completed, ExecutionError, Sandbox, run_process
from benchmarks.app_receipts.manifest import Scenario, Variant
from benchmarks.app_receipts.measure import Artifact, Metric, failed, measured, unavailable
from benchmarks.app_receipts.schema import SCHEMA_ID, SCHEMA_VERSION, status_of, summarize, validate
from benchmarks.receipts.harness import compile_env, first_byte_diff, git_commit, runner_available, zig_version
from benchmarks.receipts.oracle import ORACLE_PIN, oracle_version, resolve_oracle
from benchmarks.receipts.targets import TARGETS, host_arch, host_system, runner_for

ROOT = Path(__file__).resolve().parents[2]

# The oracle never imports `site`, so no installed site-packages is on its
# path, and writes no bytecode into the source copy.
ORACLE_FLAGS = ("-S", "-B")


class InvalidReceipt(Exception):
    """The harness built a document its own schema refuses."""


@dataclass(frozen=True)
class MeasureContext:
    """What an extension measurement may look at."""

    scenario: Scenario
    variant: Variant
    artifact: Artifact
    # Run the artifact in the sandbox, behind an optional wrapper command.
    run: measure.Run
    # Why a run differs from the oracle, or "".
    check: measure.Check


class Measurer(Protocol):
    """An extra measurement, run only on a variant that matched the oracle.

    Its result lands in `metrics.extensions[name]`; the name
    `executedNativeShare` fills that core metric instead.
    """

    name: str

    def measure(self, context: MeasureContext) -> Metric: ...


@dataclass(frozen=True)
class Extensions:
    """Everything that plugs into the harness without changing it."""

    dependencies: DependencyProvider | None = None
    payload_readers: tuple[measure.PayloadReader, ...] = ()
    measurers: tuple[Measurer, ...] = ()


@dataclass(frozen=True)
class _Reference:
    """The verified oracle output, or why there is none."""

    record: Metric
    output: Completed | None = None
    # The failure every variant carries when there is no reference.
    failure: tuple[str, str] | None = None


def host_info(label: str = "") -> dict[str, Any]:
    """The measuring host. It never carries a host name or a path."""

    system = host_system()
    machine = host_arch()
    population = f"{system}-{machine}"
    if label:
        population = f"{population}-{label}"
    return {
        "population": population,
        "system": system,
        "release": platform.release(),
        "machine": machine,
        "cpuCount": os.cpu_count() or 0,
    }


def measure_scenario(
    scenario: Scenario,
    *,
    oracle: str | None = None,
    variants: Sequence[str] = (),
    iterations: int | None = None,
    host_label: str = "",
    extensions: Extensions | None = None,
) -> dict[str, Any]:
    """Measure a scenario and return its receipt document."""

    extensions = extensions or Extensions()
    count = iterations or scenario.iterations
    chosen = [variant for variant in scenario.variants if not variants or variant.name in variants]
    unknown = set(variants) - {variant.name for variant in chosen}
    if unknown:
        raise ValueError(f"unknown variant(s): {', '.join(sorted(unknown))}")
    host = host_info(host_label)
    resolved, oracle_full = pinned_oracle(oracle or resolve_oracle())

    with tempfile.TemporaryDirectory(prefix="pyscriptc-app-receipt-") as tmp:
        work = Path(tmp).resolve()
        scrub = _scrubber(work, scenario.root)
        source = work / "source"
        shutil.copytree(scenario.source, source, ignore=shutil.ignore_patterns("__pycache__"))
        source_digest = tree_digest(source)
        sandbox = Sandbox(work, scenario.files, dict(scenario.env))

        provider = extensions.dependencies or (
            LockedSiteDirectory(scenario.dependency_site) if scenario.dependency_site else NoDependencies()
        )
        prepared: PreparedDependencies | None = None
        try:
            prepared = provider.prepare(scenario, work)
        except DependencyError as error:
            detail = scrub(str(error))
            dependencies = failed(detail)
            reference = _Reference(unavailable("the dependencies failed"), failure=("dependency-failure", detail))
        else:
            dependencies = measured(
                provider=prepared.provider,
                distributions=[{"name": name, "version": version} for name, version in prepared.distributions],
            )
            reference = _run_oracle(scenario, resolved, source, sandbox, prepared, scrub)

        rows = [
            _VariantRun(
                scenario=scenario,
                variant=variant,
                work=work,
                source=source,
                sandbox=sandbox,
                prepared=prepared,
                reference=reference,
                iterations=count,
                population=host["population"],
                extensions=extensions,
                scrub=scrub,
            ).measure()
            for variant in chosen
        ]

    document = {
        "schema": SCHEMA_ID,
        "schemaVersion": SCHEMA_VERSION,
        "generated": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit": git_commit(),
        "toolchain": {
            "pyscriptc": _compiler_version(),
            "oracle": oracle_full,
            "zig": zig_version(),
            "clang": _first_line(["clang", "--version"]),
        },
        "host": host,
        "scenario": {
            "name": scenario.name,
            "description": scenario.description,
            "manifestSha256": _sha256(scenario.manifest.read_bytes()),
            "sourceSha256": source_digest,
            "lock": (
                {"file": scenario.lock.name, "sha256": _sha256(scenario.lock.read_bytes())} if scenario.lock else None
            ),
            "iterations": count,
        },
        "dependencies": dependencies,
        "oracle": reference.record,
        "variants": rows,
        "summary": summarize(rows),
    }
    return document


def pinned_oracle(candidate: str | None) -> tuple[str | None, str]:
    """`(executable, version string)` when `candidate` is the pinned CPython, else `(None, "")`.

    An explicit `--oracle` is held to the same pin as a resolved one.
    """

    if candidate is None:
        return None, ""
    try:
        version, full = oracle_version(candidate)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None, ""
    if version != ORACLE_PIN:
        return None, ""
    return candidate, full


def _run_oracle(
    scenario: Scenario,
    oracle: str | None,
    source: Path,
    sandbox: Sandbox,
    prepared: PreparedDependencies,
    scrub: Callable[[str], str],
) -> _Reference:
    if oracle is None:
        reason = "no pinned CPython 3.14 oracle on this host (set PYSC_ORACLE)"
        return _Reference(unavailable(reason), failure=("unsupported-runner", reason))
    command = [oracle, *ORACLE_FLAGS]
    for part in scenario.oracle_command[1:]:
        command.append(part.replace("{entry}", str(source / scenario.entry)).replace("{source}", str(source)))
    command += scenario.args
    path = os.pathsep.join(str(directory) for directory in (source, *prepared.site_dirs))
    try:
        sandbox.reset()
        output = run_process(
            command,
            cwd=sandbox.run_dir,
            env=sandbox.env({"PYTHONPATH": path}),
            stdin=_stdin(scenario),
            timeout=scenario.timeout,
        )
    except ExecutionError as error:
        detail = scrub(f"the oracle did not complete: {error}")
        return _Reference(failed(detail), failure=("oracle-mismatch", detail))
    expected = Completed(
        scenario.expected_stdout.read_bytes(),
        scenario.expected_stderr.read_bytes() if scenario.expected_stderr else b"",
        scenario.expected_exit_code,
        0.0,
        None,
    )
    difference = describe_difference(output, expected)
    record = measured(
        exitCode=output.returncode,
        stdoutBytes=len(output.stdout),
        stdoutSha256=_sha256(output.stdout),
        stderrBytes=len(output.stderr),
        stderrSha256=_sha256(output.stderr),
        matchesExpected=not difference,
    )
    if difference:
        detail = scrub(f"the oracle does not reproduce the expectation: {difference}")
        return _Reference(record, failure=("oracle-mismatch", detail))
    return _Reference(record, output=output)


@dataclass
class _VariantRun:
    scenario: Scenario
    variant: Variant
    work: Path
    source: Path
    sandbox: Sandbox
    prepared: PreparedDependencies | None
    reference: _Reference
    iterations: int
    population: str
    extensions: Extensions
    scrub: Callable[[str], str]

    def __post_init__(self) -> None:
        self.failures: list[dict[str, str]] = []
        self.runner, self.no_runner = resolve_runner(self.variant.target)

    def fail(self, kind: str, detail: str) -> None:
        self.failures.append({"kind": kind, "detail": self.scrub(detail) or kind})

    def measure(self) -> dict[str, Any]:
        reason = "the variant was not compiled"
        compile_record = unavailable(reason)
        parity = unavailable(reason)
        metrics: dict[str, Any] = {
            name: unavailable(reason)
            for name in ("artifact", "dependencyPayload", "planes", "requiresLibpython", "coldStart", "memory")
        }
        metrics["executedNativeShare"] = unavailable(measure.NO_EXECUTION_TRACE)
        metrics["extensions"] = {}

        artifact = None
        if self.prepared is None:
            assert self.reference.failure is not None
            self.fail(*self.reference.failure)
        else:
            artifact, compile_record = self.compile(self.prepared)
        if artifact is not None:
            self.static_metrics(artifact, metrics)
            parity = self.run(artifact, metrics)

        for name, value in metrics.items():
            entries = value.items() if name == "extensions" else [(name, value)]
            for metric_name, metric in entries:
                if metric["status"] == "failed":
                    self.fail("measurement-failure", f"{metric_name}: {metric['reason']}")
                    metric["reason"] = self.scrub(metric["reason"])
                elif metric["status"] == "unavailable":
                    metric["reason"] = self.scrub(metric["reason"])

        population = self.population
        if self.runner not in ("", "native"):
            population = f"{population}+{self.runner}"
        return {
            "name": self.variant.name,
            "compileArgs": list(self.variant.compile_args),
            "target": self.variant.target,
            "execution": {"runner": self.runner, "population": population},
            "status": status_of(self.failures),
            "failures": self.failures,
            "compile": compile_record,
            "parity": parity,
            "metrics": metrics,
        }

    def compile(self, prepared: PreparedDependencies) -> tuple[Artifact | None, Metric]:
        output = self.work / "variants" / self.variant.name / "app"
        output.parent.mkdir(parents=True)
        replacements = {
            "{source}": str(self.source),
            "{scenario}": str(self.scenario.root),
            "{repo}": str(ROOT),
            "{lock}": str(self.scenario.lock) if self.scenario.lock else None,
            "{deps}": str(prepared.site_dirs[0]) if prepared.site_dirs else None,
        }
        extra: list[str] = []
        for argument in self.variant.compile_args:
            for token, value in replacements.items():
                if token not in argument:
                    continue
                if value is None:
                    detail = f"compile arguments use {token}, which this scenario does not provide"
                    self.fail("compile-error", detail)
                    return None, failed(detail)
                argument = argument.replace(token, value)
            extra.append(argument)
        extra += prepared.compile_args
        if self.variant.target:
            extra += ["--target", target_triple(self.variant.target)]
            if not any(argument.split("=", 1)[0] == "--driver" for argument in extra):
                extra += ["--driver", "zig"]
        entry = str(self.source / self.scenario.entry)
        command = [sys.executable, "-m", "pyscriptc", "compile", entry, "--emit", "bin", "-o", str(output), *extra]
        env = compile_env()
        env.update(prepared.compile_env)
        started = time.perf_counter()
        try:
            done = run_process(command, cwd=self.source, env=env, timeout=self.scenario.compile_timeout)
        except ExecutionError as error:
            self.fail("compile-error", f"the compile did not complete: {error}")
            return None, failed(self.scrub(str(error)))
        duration = round((time.perf_counter() - started) * 1000.0, 3)
        if done.returncode != 0:
            kind, detail = classify_compile_failure(done)
            self.fail(kind, detail)
            return None, failed(self.scrub(detail))
        artifact = locate_artifact(done.stdout, output, self.source)
        if artifact is None:
            detail = "the compile succeeded but produced no artifact"
            self.fail("compile-error", detail)
            return None, failed(detail)
        return artifact, measured(durationMs=duration)

    def static_metrics(self, artifact: Artifact, metrics: dict[str, Any]) -> None:
        """Everything read from the files, before anything runs."""

        metrics["artifact"] = measure.artifact_size(artifact)
        metrics["dependencyPayload"] = _measurement(
            measure.dependency_payload(artifact, self.extensions.payload_readers)
        )
        planes, requires, names = measure.plane_metrics(artifact.report)
        metrics["planes"] = planes
        metrics["requiresLibpython"] = requires
        if self.variant.planes.declared:
            mismatches, unverifiable = measure.check_planes(self.variant.planes, planes, requires, names)
            if mismatches:
                self.fail("plane-expectation", "; ".join(mismatches))
            if unverifiable:
                self.fail("measurement-failure", "cannot verify " + "; ".join(unverifiable))

    def run(self, artifact: Artifact, metrics: dict[str, Any]) -> Metric:
        """The parity run and, when it matches, the repeated measurements."""

        def skip(reason: str) -> None:
            metrics["coldStart"] = unavailable(reason)
            metrics["memory"] = unavailable(reason)

        reference = self.reference.output
        blocked = self.reference.failure
        if blocked is None and self.no_runner:
            blocked = ("unsupported-runner", self.no_runner)
        if blocked is not None or reference is None:
            assert blocked is not None
            self.fail(*blocked)
            skip(f"not run: {blocked[1]}")
            return unavailable(self.scrub(f"not run: {blocked[1]}"))

        def run(wrapper: Sequence[str]) -> Completed:
            command = [*wrapper]
            if self.runner != "native":
                command.append(self.runner)
                if self.runner == "wasmtime":
                    command.append("--dir=.")
            command += [str(artifact.executable), *self.scenario.args]
            self.sandbox.reset()
            assert self.prepared is not None
            run_env = dict(self.prepared.run_env)
            # A host-libpython file artifact has no dependency tree; the
            # locked staging directory is its runtime dependency surface. A
            # onefile artifact is also one file, but its `-o` bundle tree
            # remains beside it and already carries the same dependencies.
            carries_tree = artifact.output.is_dir() and any(
                path.is_dir() for path in artifact.output.glob("lib/python*/site-packages")
            )
            if artifact.root.is_file() and not carries_tree and self.prepared.site_dirs and "PYTHONPATH" not in run_env:
                run_env["PYTHONPATH"] = os.pathsep.join(str(directory) for directory in self.prepared.site_dirs)
            return run_process(
                command,
                cwd=self.sandbox.run_dir,
                env=self.sandbox.env(run_env),
                stdin=_stdin(self.scenario),
                timeout=self.scenario.timeout,
            )

        def check(completed: Completed) -> str:
            return describe_difference(completed, reference)

        try:
            first = run(())
        except ExecutionError as error:
            self.fail("run-failure", str(error))
            skip("not timed: the artifact did not complete")
            return failed(self.scrub(str(error)))
        parity = measured(
            stdout=first.stdout == reference.stdout,
            stderr=first.stderr == reference.stderr,
            exitCode=first.returncode == reference.returncode,
            actualExitCode=first.returncode,
            firstRunMs=round(first.elapsed_ms, 3),
        )
        difference = check(first)
        if difference:
            if first.returncode < 0 and first.returncode != reference.returncode:
                tail = _tail(first.stderr)
                self.fail("run-failure", f"signal {-first.returncode} ended the artifact. {tail}".strip())
            else:
                self.fail("byte-mismatch", difference)
            skip("not timed: the artifact does not match the oracle")
            return parity

        metrics["coldStart"] = measure.cold_start(self.iterations, run, check)
        metrics["memory"] = measure.peak_memory(self.iterations, run, check, runner=self.runner)
        context = MeasureContext(self.scenario, self.variant, artifact, run, check)
        for measurer in self.extensions.measurers:
            try:
                value = dict(measurer.measure(context))
            except Exception as error:  # a measurer is extension code
                value = failed(f"{type(error).__name__}: {error}")
            value = _measurement(value)
            if measurer.name == "executedNativeShare":
                metrics[measurer.name] = value
            else:
                metrics["extensions"][measurer.name] = value
        return parity


def _measurement(value: Any) -> Metric:
    """What extension code returned, if it is a measurement object."""

    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        return failed("extension code returned a value that is not JSON")
    if isinstance(value, dict):
        status = value.get("status")
        if status == "measured" or (status in ("unavailable", "failed") and value.get("reason")):
            return dict(value)
    return failed("extension code returned no measurement object")


def describe_difference(actual: Completed, expected: Completed) -> str:
    """Which of stdout, stderr and the exit code differ, or ""."""

    parts: list[str] = []
    if actual.returncode != expected.returncode:
        parts.append(f"exit code {actual.returncode}, expected {expected.returncode}")
    for stream in ("stdout", "stderr"):
        difference = first_byte_diff(getattr(actual, stream), getattr(expected, stream))
        if difference:
            parts.append(f"{stream} {difference}")
            # DIAGNOSTIC PROBE for #1990 - not for merge: the first-byte
            # report hides everything after the divergence. Print both
            # streams in full so the CI log carries the actual bytes.
            parts.append(f"{stream} actual={getattr(actual, stream)!r}")
            parts.append(f"{stream} expected={getattr(expected, stream)!r}")
    return "; ".join(parts)


def target_triple(target: str) -> str:
    """The triple behind a matrix name; any other string is a triple already."""

    for row in TARGETS:
        if target == row.name:
            return row.triple
    return target


def resolve_runner(target: str | None) -> tuple[str, str]:
    """`(runner, "")` when this host can run the build, else `("", reason)`."""

    if target is None:
        return "native", ""
    for row in TARGETS:
        if target in (row.name, row.triple):
            runner = runner_for(row)
            if not runner:
                return "", row.compile_only_reason or "no runner for this target on this host"
            if not runner_available(runner):
                return "", f"{runner} is not installed on this host"
            return runner, ""
    return "", f"target {target} is not in the receipt target matrix, so the harness has no runner for it"


def classify_compile_failure(done: Completed) -> tuple[str, str]:
    """A refusal is the compiler declining the program; an error is anything else."""

    text = done.stderr.decode("utf-8", "replace")
    code = re.search(r"\bPS\d{4}\b", text)
    detail = _tail(done.stderr) or _tail(done.stdout) or "the compiler printed nothing"
    if done.returncode == 3 or (done.returncode > 0 and code is not None):
        if code is not None and code.group(0) not in detail:
            detail = f"{code.group(0)}: {detail}"
        return "compile-refusal", detail
    return "compile-error", f"exit {done.returncode}: {detail}"


def locate_artifact(stdout: bytes, output: Path, cwd: Path) -> Artifact | None:
    """The artifact of a successful compile, from the path the compiler printed."""

    lines = [line.strip() for line in stdout.decode("utf-8", "replace").splitlines() if line.strip()]
    printed = [cwd / lines[-1]] if lines else []
    # A wasm build writes `.wasm` beside the requested path.
    wasm = [path.with_suffix(".wasm") for path in (*printed, output)]
    for executable in (*printed, *wasm, output):
        if executable.is_file() and executable.stat().st_size > 0:
            root = output if output.is_dir() and executable.is_relative_to(output) else executable
            return Artifact(executable=executable, root=root, output=output)
    return None


def tree_digest(root: Path) -> str:
    """One digest over the relative paths and bytes of a source tree."""

    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        data = path.read_bytes()
        digest.update(f"{path.relative_to(root).as_posix()}\0{len(data)}\0".encode())
        digest.update(data)
    return digest.hexdigest()


def write_receipt(document: dict[str, Any], outdir: Path) -> list[Path]:
    """Write the JSON document and its summary. An invalid document is refused.

    The file name carries the host population, so a run on another host
    never overwrites or joins this one.
    """

    problems = validate(document)
    if problems:
        raise InvalidReceipt("; ".join(problems))
    outdir.mkdir(parents=True, exist_ok=True)
    stem = f"{document['scenario']['name']}.{document['host']['population']}"
    receipt = outdir / f"{stem}.json"
    summary = outdir / f"{stem}.md"
    temporary = outdir / f".{stem}.json.tmp"
    temporary.write_text(json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(receipt)
    summary.write_text(summary_text(document), encoding="utf-8")
    return [receipt, summary]


def summary_text(document: dict[str, Any]) -> str:
    """The receipt as a short markdown report."""

    scenario = document["scenario"]
    oracle = document["toolchain"]["oracle"].split(" ")[0] or "unavailable"
    lines = [
        f"## {scenario['name']} on {document['host']['population']}",
        "",
        f"Oracle CPython {oracle}, {scenario['iterations']} samples per timed metric, "
        f"commit {document['commit'][:12] or 'unknown'}.",
        "",
        "| variant | status | artifact | dependencies | native/island/demoted | libpython | cold start | peak RSS |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    def cell(metric: Metric, render: Callable[[Metric], str]) -> str:
        return render(metric) if metric["status"] == "measured" else metric["status"]

    for row in document["variants"]:
        metrics = row["metrics"]
        cells = [
            row["name"],
            row["status"],
            cell(metrics["artifact"], lambda m: _size(m["bytes"])),
            cell(metrics["dependencyPayload"], lambda m: _size(m["bytes"])),
            cell(metrics["planes"], lambda m: f"{m['native']}/{m['island']}/{m['demoted']}"),
            cell(metrics["requiresLibpython"], lambda m: "yes" if m["value"] else "no"),
            cell(metrics["coldStart"], lambda m: f"{m['median']:.1f} ms"),
            cell(metrics["memory"], lambda m: _size(m["median"])),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    findings = [
        f"- `{row['name']}` {failure['kind']}: {failure['detail']}"
        for row in document["variants"]
        for failure in row["failures"]
    ]
    if findings:
        lines += ["", "### Findings", "", *findings]
    return "\n".join(lines) + "\n"


def _size(value: int) -> str:
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KiB"
    return f"{value / (1024 * 1024):.2f} MiB"


def _scrubber(work: Path, scenario: Path) -> Callable[[str], str]:
    """Replace local directories in free text: a receipt may be published."""

    pairs = [(str(work), "<work>"), (str(scenario), "<scenario>"), (str(ROOT), "<repo>"), (str(Path.home()), "~")]
    # macOS reports a temporary path with and without the `/private` prefix.
    pairs.insert(1, (str(work).removeprefix("/private"), "<work>"))

    def scrub(text: str) -> str:
        for path, label in pairs:
            if len(path) > 1:
                text = text.replace(path, label)
        return text

    return scrub


def _stdin(scenario: Scenario) -> bytes:
    return scenario.stdin.read_bytes() if scenario.stdin else b""


def _tail(data: bytes, lines: int = 3) -> str:
    rows = [row.strip() for row in data.decode("utf-8", "replace").splitlines() if row.strip()]
    return " | ".join(rows[-lines:])[:600]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _compiler_version() -> str:
    try:
        return metadata.version("pyscriptc")
    except metadata.PackageNotFoundError:
        return ""


def _first_line(command: list[str]) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.splitlines()[0].strip() if done.stdout.strip() else ""
