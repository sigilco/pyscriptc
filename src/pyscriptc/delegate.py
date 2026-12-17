# SPDX-License-Identifier: Apache-2.0
"""Foreign delegate targets: descriptors, kernel markers and subprocess handoff."""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from pyscriptc.errors import SpikeError
from pyscriptc.tacc import tget

SUPPORTED_DELEGATE_SCHEMA = 1
_KINDS = frozenset({"compile", "binding"})
_KERNEL = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(\.loop)?=([A-Za-z_][A-Za-z0-9_.]*(?:\([^\n()]*\))?)$")


class DelegateError(SpikeError):
    """A delegate descriptor, kernel marker or handoff failure."""


@dataclass(frozen=True)
class DelegateDescriptor:
    name: str
    kind: str
    path: Path
    gate_skip: bool
    compile_argv: tuple[str, ...]
    artifact_suffix: str
    run_argv: tuple[str, ...]
    pass_argv: bool


@dataclass(frozen=True)
class KernelMarker:
    name: str
    loop: bool
    decorator: str


def _err(code: str, message: str) -> DelegateError:
    return DelegateError(code, message)


def load_delegate(name_or_path: str) -> DelegateDescriptor:
    """Load one built-in delegate descriptor, or a TOML descriptor by path."""
    candidate = Path(name_or_path)
    if candidate.suffix == ".toml" or candidate.exists():
        path = candidate.expanduser().resolve()
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise _err("PS4306", f"delegate descriptor {path} could not be read: {exc.strerror or exc}") from exc
        return parse_descriptor(text, path=path)
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", name_or_path):
        raise _err(
            "PS4306", f"unknown delegate {name_or_path!r}; expected codon, micropython, mojo, or a descriptor TOML path"
        )
    resource = resources.files("pyscriptc").joinpath("delegates", f"{name_or_path}.toml")
    if not resource.is_file():
        raise _err(
            "PS4306", f"unknown delegate {name_or_path!r}; expected codon, micropython, mojo, or a descriptor TOML path"
        )
    return parse_descriptor(resource.read_text(encoding="utf-8"), path=Path(str(resource)))


def parse_descriptor(text: str, *, path: Path) -> DelegateDescriptor:
    try:
        data: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise _err("PS4306", f"delegate descriptor {path} is not valid TOML: {exc}") from exc
    header = tget(data, 'delegate')
    if not isinstance(header, dict):
        raise _err("PS4306", f"delegate descriptor {path} has no [delegate] table")
    unknown = set(header) - {"schema", "name", "kind"}
    if unknown:
        raise _err("PS4306", f"delegate descriptor {path}: unknown [delegate] key {sorted(unknown)[0]}")
    if tget(header, 'schema') != SUPPORTED_DELEGATE_SCHEMA:
        raise _err("PS4306", f"delegate descriptor {path} pins unsupported schema {tget(header, 'schema')!r}")
    name = tget(header, 'name')
    kind = tget(header, 'kind')
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
        raise _err("PS4306", f"delegate descriptor {path}: [delegate].name must be a lowercase identifier")
    if kind not in _KINDS:
        raise _err("PS4306", f"delegate descriptor {path}: [delegate].kind must be one of {sorted(_KINDS)}")
    gate = tget(data, 'gate', {})
    if not isinstance(gate, dict) or set(gate) - {"skip"}:
        raise _err("PS4306", f"delegate descriptor {path}: [gate] accepts only skip")
    compile_table = tget(data, 'compile', {})
    run_table = tget(data, 'run', {})
    if not isinstance(compile_table, dict):
        raise _err("PS4306", f"delegate descriptor {path}: [compile] must be a table")
    if not isinstance(run_table, dict):
        raise _err("PS4306", f"delegate descriptor {path}: [run] must be a table")
    for section, entries, allowed in (
        ("compile", compile_table, frozenset({"argv", "artifact_suffix"})),
        ("run", run_table, frozenset({"argv", "pass_argv"})),
    ):
        unknown_keys = sorted(set(entries) - allowed)
        if unknown_keys:
            raise _err("PS4306", f"delegate descriptor {path}: unknown [{section}] key {unknown_keys[0]}")
    if kind == "compile":
        if not isinstance(tget(compile_table, 'argv'), list):
            raise _err("PS4306", f"delegate descriptor {path}: [compile].argv is required for a compile delegate")
        if not isinstance(tget(run_table, 'argv'), list):
            raise _err("PS4306", f"delegate descriptor {path}: [run].argv is required for a compile delegate")
    compile_argv = _argv(tget(compile_table, 'argv', []), path=path, section="compile")
    run_argv = _argv(tget(run_table, 'argv', []), path=path, section="run")
    suffix = tget(compile_table, 'artifact_suffix', "")
    if not isinstance(suffix, str):
        raise _err("PS4306", f"delegate descriptor {path}: [compile].artifact_suffix must be a string")
    pass_argv = tget(run_table, 'pass_argv', False)
    if not isinstance(pass_argv, bool):
        raise _err("PS4306", f"delegate descriptor {path}: [run].pass_argv must be boolean")
    return DelegateDescriptor(
        name=name,
        kind=kind,
        path=path,
        gate_skip=bool(tget(gate, 'skip', False)),
        compile_argv=tuple(compile_argv),
        artifact_suffix=suffix,
        run_argv=tuple(run_argv),
        pass_argv=pass_argv,
    )


def _argv(items: list[Any], *, path: Path, section: str) -> list[str]:
    out: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item:
            raise _err("PS4306", f"delegate descriptor {path}: [{section}].argv entries must be non-empty strings")
        out.append(item)
    return out


def parse_kernel(spec: str) -> KernelMarker:
    match = _KERNEL.match(spec)
    if match is None:
        raise _err(
            "PS4308",
            f"invalid kernel marker {spec!r}; use NAME=DECORATOR or NAME.loop=DECORATOR",
        )
    return KernelMarker(match.group(1), bool(match.group(2)), match.group(3))


def instrument_source(source: Path, specs: list[str], directory: Path) -> Path:
    """Copy `source` into `directory`, applying kernel markers to the copy only."""
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise _err("PS4309", f"delegate source {source} could not be read: {exc.strerror or exc}") from exc
    markers = [parse_kernel(spec) for spec in specs]
    lines = text.splitlines(keepends=True)
    insertions: list[tuple[int, str]] = []
    for marker in markers:
        index, indent = _find_function(lines, marker.name)
        if index < 0:
            raise _err(
                "PS4308", f"kernel marker target {marker.name!r} is not a top-level or nested function in {source}"
            )
        if marker.loop:
            loop_index, loop_indent = _find_first_loop(lines, index, indent)
            if loop_index < 0:
                raise _err("PS4308", f"kernel marker target {marker.name!r} has no for loop for {marker.decorator}")
            insertions.append((loop_index, f"{loop_indent}@{marker.decorator}\n"))
        else:
            insertions.append((index, f"{indent}@{marker.decorator}\n"))
    for index, line in sorted(insertions, reverse=True):
        lines.insert(index, line)
    directory.mkdir(parents=True, exist_ok=True)
    handoff = directory / source.name
    handoff.write_text("".join(lines), encoding="utf-8")
    return handoff


def _find_function(lines: list[str], name: str) -> tuple[int, str]:
    pattern = re.compile(rf"^(?P<indent>[ \t]*)(?:async[ \t]+)?def[ \t]+{re.escape(name)}[ \t]*\(")
    for index, line in enumerate(lines):
        match = pattern.match(line)
        if match is not None:
            return index, match.group("indent")
    return -1, ""


def _find_first_loop(lines: list[str], def_index: int, def_indent: str) -> tuple[int, str]:
    width = len(def_indent.expandtabs(8))
    for index in range(def_index + 1, len(lines)):
        line = lines[index]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = line[: len(line) - len(line.lstrip())]
        current = len(indent.expandtabs(8))
        if current <= width and not stripped.startswith((")", "]", "}")):
            break
        if current > width and stripped.startswith("for "):
            return index, indent
    return -1, ""


def kernel_specs(args: Any) -> list[str]:
    specs = list(getattr(args, "kernel", []) or [])
    names = [parse_kernel(spec).name for spec in specs]
    if len(names) != len(set(names)):
        raise _err("PS4308", "repeated --kernel entries must name distinct functions")
    return specs


def validate_gate(descriptor: DelegateDescriptor, source: Path) -> None:
    if descriptor.gate_skip:
        return
    try:
        ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    except SyntaxError as exc:
        raise _err("PS4307", f"{source}: delegate {descriptor.name} accepts Python syntax only: {exc}") from exc


def artifact_path(source: Path, output: str | None, suffix: str) -> Path:
    if output:
        path = Path(output).expanduser()
    else:
        path = source.with_suffix(suffix)
    resolved = path.resolve()
    if resolved == source.resolve() or resolved.suffix == ".py":
        raise _err(
            "PS4309", f"delegate artifact {resolved} collides with the Python source namespace; choose a non-.py output"
        )
    if suffix and resolved.suffix != suffix:
        raise _err("PS4309", f"delegate artifact {resolved} must use the declared {suffix} suffix")
    return resolved


def substitute(argv: tuple[str, ...], values: dict[str, str]) -> list[str]:
    out: list[str] = []
    for item in argv:
        rendered = item
        for key, value in values.items():
            rendered = rendered.replace("{" + key + "}", value)
        leftover = re.search(r"\{[A-Za-z_][A-Za-z0-9_]*\}", rendered)
        if leftover is not None:
            raise _err("PS4306", f"delegate command entry {item!r} carries unknown placeholder {leftover.group(0)!r}")
        out.append(rendered)
    return out


def run_process(argv: list[str], *, missing_code: str = "PS4307", cwd: Path | None = None) -> int:
    if not argv:
        raise _err("PS4306", "delegate descriptor produced an empty command")
    executable = argv[0]
    if os.sep not in executable and shutil.which(executable) is None:
        raise _err(missing_code, f"delegate tool {executable!r} is not on PATH")
    try:
        return subprocess.run(argv, check=False, cwd=cwd).returncode
    except OSError as exc:
        raise _err(missing_code, f"delegate tool {executable!r} could not run: {exc.strerror or exc}") from exc


def delegate_compile(args: Any, source: Path) -> int | None:
    """Compile through the selected delegate instead of pyscriptc's LLVM pipeline."""
    if not source.is_file():
        raise _err(
            "PS4309", f"delegate source {source} must be a Python file; directory programs are not delegated yet"
        )
    kernels = kernel_specs(args)
    descriptor = load_delegate(args.delegate)
    if descriptor.kind == "binding":
        if getattr(args, "kernel", None):
            raise _err("PS4308", f"delegate {descriptor.name} has no source kernel markers; it reuses --emit binding")
        # The foreign-binding target deliberately reuses the stable export lane.
        args.emit = "binding"
        args.delegate = None
        return None  # the caller resumes the normal compile path
    validate_gate(descriptor, source)
    with tempfile.TemporaryDirectory(prefix="pyscriptc-delegate-") as temp:
        handoff = instrument_source(source, kernels, Path(temp))
        artifact = artifact_path(source, getattr(args, "output", None), descriptor.artifact_suffix)
        artifact.parent.mkdir(parents=True, exist_ok=True)
        values = {
            "source": str(source),
            "handoff": str(handoff),
            "artifact": str(artifact),
            "artifact_dir": str(artifact.parent),
            "module": artifact.stem,
        }
        argv = substitute(descriptor.compile_argv, values)
        code = run_process(argv, cwd=Path(temp))
        if code != 0:
            raise _err("PS4307", f"delegate {descriptor.name} build failed with exit code {code}")
        if not artifact.is_file():
            raise _err("PS4309", f"delegate {descriptor.name} did not produce the declared artifact {artifact}")
        print(artifact, flush=True)
        if getattr(args, "run", False):
            command = substitute(descriptor.run_argv, values)
            if descriptor.pass_argv:
                command.extend(list(getattr(args, "run_argv", []) or []))
            return run_process(command, cwd=artifact.parent)
        return 0


def delegate_run(args: Any, source: Path) -> int:
    """Build if needed and run through the selected delegate, streaming stdout/stderr."""
    if not source.is_file():
        raise _err(
            "PS4309", f"delegate source {source} must be a Python file; directory programs are not delegated yet"
        )
    kernels = kernel_specs(args)
    descriptor = load_delegate(args.delegate)
    if descriptor.kind != "compile":
        raise _err("PS4309", f"delegate {descriptor.name} is a {descriptor.kind} target and has no executable run lane")
    validate_gate(descriptor, source)
    run_argv = list(getattr(args, "run_argv", []) or [])
    if run_argv and not descriptor.pass_argv:
        raise _err("PS4309", f"delegate {descriptor.name} does not accept program arguments")
    with tempfile.TemporaryDirectory(prefix="pyscriptc-delegate-") as temp:
        temp_path = Path(temp)
        handoff = instrument_source(source, kernels, temp_path)
        artifact = temp_path / f"{source.stem}{descriptor.artifact_suffix}"
        values = {
            "source": str(source),
            "handoff": str(handoff),
            "artifact": str(artifact),
            "artifact_dir": str(artifact.parent),
            "module": artifact.stem,
        }
        build = substitute(descriptor.compile_argv, values)
        code = run_process(build, cwd=temp_path)
        if code != 0:
            raise _err("PS4307", f"delegate {descriptor.name} build failed with exit code {code}")
        if not artifact.is_file():
            raise _err("PS4309", f"delegate {descriptor.name} did not produce the declared artifact {artifact}")
        command = substitute(descriptor.run_argv, values)
        if descriptor.pass_argv:
            command.extend(run_argv)
        return run_process(command, cwd=artifact.parent)
