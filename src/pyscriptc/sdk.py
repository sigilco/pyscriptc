"""The pyscriptc SDK: the compiler as a library (issue #2278).

The rustc layer of the integration surface. These functions are the stable
programmatic surface over the compiler's entry points; the CLI degrades
into a thin shim over them, and compiler internals move freely underneath.
Every result mirrors the envelope schema of schema/ - the notes a build
returns are the same records the audit stream emits, generated from the
one schema document family.

```python
from pyscriptc import build, run, verify

result = build("app.py", emit="bin", strict=True)
result.ok        # the compile produced an artifact without refusals
result.notes     # the audit stream: every islanded unit, named once
result.fences    # the typed diagnostics of a refusal
result.artifact  # the artifact path when ok
```

The wrapping is thin by design: the SDK drives the same pipeline the CLI
does, through the CLI's own parser so defaults cannot drift, and reads the
compile's report sidecar for the typed records. Strictness keywords are
the API-first surface of #2233; the CLI flags are their projection.

`check` arrives with the check command of #2279 - it is a pipeline mode
that does not exist yet, and the SDK does not fake it with a partial emit.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pyscriptc.sdk_types import CompileReport, Diagnostic, Note


class _FdCapture:
    """Capture everything written to fds 1 and 2 - including child process
    output, which a sys.stdout redirect cannot see - into text attributes."""

    def __init__(self) -> None:
        self.out_text = ""
        self.err_text = ""

    def __enter__(self) -> _FdCapture:
        self._out_pipe = os.pipe()
        self._err_pipe = os.pipe()
        self._saved_out = os.dup(1)
        self._saved_err = os.dup(2)
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(self._out_pipe[1], 1)
        os.dup2(self._err_pipe[1], 2)
        os.close(self._out_pipe[1])
        os.close(self._err_pipe[1])
        return self

    def __exit__(self, *exc: object) -> None:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(self._saved_out, 1)
        os.dup2(self._saved_err, 2)
        os.close(self._saved_out)
        os.close(self._saved_err)
        # No writer remains after the restore, so the reads terminate.
        with os.fdopen(self._out_pipe[0], "rb") as reader:
            self.out_text = reader.read().decode("utf-8", "replace")
        with os.fdopen(self._err_pipe[0], "rb") as reader:
            self.err_text = reader.read().decode("utf-8", "replace")


@dataclass
class BuildResult:
    """The result of one build(). The report sidecar is the compile's own
    account; ok, outcome, notes and fences read out of it."""

    ok: bool
    outcome: str
    artifact: Path | None
    report: CompileReport
    notes: list[Note]
    fences: list[Diagnostic]
    requires_libpython: bool
    stdout: str = ""
    stderr: str = ""
    returncode: int = 0


@dataclass
class RunResult:
    """The result of one run(): the build plus the execution account."""

    build: BuildResult
    returncode: int
    stdout: str
    stderr: str


@dataclass
class VerifyResult:
    """The result of one verify(): the both-worlds byte evidence."""

    ok: bool
    verdict: str
    report: dict[str, Any] = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""


def _cli_parser():
    from pyscriptc.cli._main import build_parser

    return build_parser()


def _compile_once(
    source: Path,
    output: Path,
    *,
    emit: str,
    strict: bool | None,
    strict_modules: list[str] | None,
    target: str | None,
    driver: str | None,
    extra: list[str],
) -> tuple[int, str, str]:
    """Drive the compile pipeline in-process through the CLI parser, so the
    SDK's defaults are the CLI's by construction. The strictness knobs map
    to the flag family: strict None leaves the environment posture alone,
    strict True is --strict, strict False is --no-strict."""
    argv = ["compile", str(source), "-o", str(output), "--emit", emit]
    if strict is True:
        argv.append("--strict")
    elif strict is False:
        argv.append("--no-strict")
    if strict_modules:
        argv.extend(["--strict-modules", ",".join(strict_modules)])
    if target:
        argv.extend(["--target", target])
    if driver:
        argv.extend(["--driver", driver])
    argv.extend(extra)
    args = _cli_parser().parse_args(argv)

    from pyscriptc.cli._main import compile_cmd

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            rc = compile_cmd(args)
        except SystemExit as exc:
            rc = int(exc.code or 0) if isinstance(exc.code, int) else 1
        except BaseException as exc:  # the refusal paths raise through the CLI
            rc = 3
            err_buf.write(f"{type(exc).__name__}: {exc}\n")
    return rc, out_buf.getvalue(), err_buf.getvalue()


def _read_report(output: Path) -> CompileReport:
    report_path = Path(str(output) + ".report.json")
    if report_path.exists():
        return json.loads(report_path.read_text())  # type: ignore[no-any-return]
    return {}  # type: ignore[return-value]


def build(
    source: str | Path,
    *,
    output: str | Path | None = None,
    emit: str = "bin",
    strict: bool | None = None,
    strict_modules: list[str] | None = None,
    target: str | None = None,
    driver: str | None = None,
    extra: list[str] | None = None,
) -> BuildResult:
    """Compile source into an artifact. The result mirrors the compile-report
    schema: outcome is native/mixed/island/fences, notes the audit stream,
    fences the typed refusal diagnostics of a strict compile."""
    src = Path(source)
    out = Path(output) if output else src.with_suffix("")
    rc, stdout, stderr = _compile_once(
        src,
        out,
        emit=emit,
        strict=strict,
        strict_modules=strict_modules,
        target=target,
        driver=driver,
        extra=list(extra or []),
    )
    report = _read_report(out)
    notes = list(report.get("notes", []))
    fences = list(report.get("fences", []))
    artifact = out if out.exists() else None
    outcome = str(report.get("outcome") or ("fences" if rc == 3 else "native"))
    return BuildResult(
        ok=rc == 0 and artifact is not None,
        outcome=outcome,
        artifact=artifact,
        report=report,
        notes=notes,
        fences=fences,
        requires_libpython=bool(report.get("requiresLibpython", False)),
        stdout=stdout,
        stderr=stderr,
        returncode=rc,
    )


def run(
    source: str | Path,
    *,
    args: list[str] | None = None,
    strict: bool | None = None,
    strict_modules: list[str] | None = None,
    cache: bool = True,
    extra: list[str] | None = None,
) -> RunResult:
    """Compile and execute in one call - the fast-loop spelling.

    The build field is a posture record (ok/returncode), not the report:
    run compiles into the content-addressed cache, where the report sidecar
    is an implementation detail. Integrators who inspect notes and fences
    call build() first - the cargo separation, run for the loop and build
    for the audit.
    """
    """Compile and execute, the fast loop as one call. The run command's own
    content-hash cache serves repeat invocations unless cache=False."""
    src = Path(source)
    argv = ["run", str(src)]
    if strict is True:
        argv.append("--strict")
    elif strict is False:
        argv.append("--no-strict")
    if strict_modules:
        argv.extend(["--strict-modules", ",".join(strict_modules)])
    if not cache:
        argv.append("--no-cache")
    argv.extend(extra or [])
    cli_args = _cli_parser().parse_args(argv)
    # main() splits the program arguments after `--` itself and posts them
    # into the namespace; the SDK takes them as a keyword instead.
    cli_args.run_argv = list(args or [])

    from pyscriptc.cli._main import run_cmd

    capture = _FdCapture()
    with capture:
        try:
            rc = run_cmd(cli_args)
        except SystemExit as exc:
            rc = int(exc.code or 0) if isinstance(exc.code, int) else 1
    build_result = BuildResult(
        ok=rc == 0,
        outcome="native",
        artifact=None,
        report={},  # type: ignore[typeddict-item]
        notes=[],
        fences=[],
        requires_libpython=False,
        returncode=rc,
    )
    return RunResult(build=build_result, returncode=rc, stdout=capture.out_text, stderr=capture.err_text)


def verify(
    source: str | Path,
    *,
    args: list[str] | None = None,
    extra: list[str] | None = None,
) -> VerifyResult:
    """The both-worlds byte evidence as one call: compile, run under CPython
    and as the binary, diff. verify is first-class - byte-evidence is the
    point of compiling Python exactly."""
    src = Path(source)
    argv = ["verify", str(src), "--json"]
    argv.extend(extra or [])
    cli_args = _cli_parser().parse_args(argv)
    cli_args.run_argv = list(args or [])

    from pyscriptc.cli._main import verify_cmd

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            rc = verify_cmd(cli_args)
        except SystemExit as exc:
            rc = int(exc.code or 0) if isinstance(exc.code, int) else 1
    stdout = out_buf.getvalue()
    report: dict[str, Any] = {}
    try:
        report = json.loads(stdout)
    except (json.JSONDecodeError, ValueError):
        pass
    verdict = str(report.get("verdict", "pass" if rc == 0 else "fail"))
    return VerifyResult(ok=rc == 0, verdict=verdict, report=report, stdout=stdout, stderr=err_buf.getvalue())


def audit(
    source: str | Path,
    *,
    sections: list[str] | None = None,
) -> dict[str, Any]:
    """The analysis envelope, v0: the coverage report of the target as a
    typed record. The full consolidation - assess/imports/infer/config as
    sections of one envelope - is the audit command of #2280; this is the
    programmatic shape already, over the existing report producer."""
    from pyscriptc.coverage import build_report

    return build_report(Path(source))  # type: ignore[no-any-return]


def run_subprocess(
    source: str | Path,
    *,
    args: list[str] | None = None,
    strict: bool | None = None,
) -> subprocess.CompletedProcess[str]:
    """The out-of-process spelling of run() for callers that need the program
    isolated: same cache, same semantics, no in-process state shared."""
    argv = [sys.executable, "-m", "pyscriptc", "run", str(source)]
    if strict is True:
        argv.append("--strict")
    elif strict is False:
        argv.append("--no-strict")
    if args:
        argv.append("--")
        argv.extend(args)
    return subprocess.run(argv, capture_output=True, text=True)
