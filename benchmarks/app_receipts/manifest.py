# SPDX-License-Identifier: Apache-2.0
"""The scenario manifest: `scenario.toml`, loaded and validated.

The loader fails closed. An unknown key, a wrong type, a missing file or
a path that leaves the scenario directory is a `ManifestError` that lists
every problem found, so a typo never silently drops an expectation.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MANIFEST_NAME = "scenario.toml"
MANIFEST_SCHEMA = 1

DEFAULT_ITERATIONS = 5
DEFAULT_TIMEOUT = 60.0
DEFAULT_COMPILE_TIMEOUT = 600.0

PLANES = ("native", "island")

# Compile flags the harness sets itself, or flags that would stop the
# compile from producing the artifact the harness measures.
OWNED_FLAGS = ("-o", "--emit", "--out-dir", "--run", "--target", "--print", "--specializations")

# Environment names a scenario may not set: each one could point a side of
# the comparison at the host's own packages.
FORBIDDEN_ENV = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")

_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")

_TOP_KEYS = {
    "schema",
    "name",
    "description",
    "source",
    "entry",
    "lock",
    "network",
    "iterations",
    "timeout",
    "compile_timeout",
    "inputs",
    "oracle",
    "expected",
    "dependencies",
    "variants",
}
_VARIANT_KEYS = {"name", "compile", "target", "planes"}
_PLANE_KEYS = {
    "requires_libpython",
    "module_top_level",
    "min_native",
    "max_island",
    "max_demoted",
    "native",
    "island",
}


class ManifestError(Exception):
    """A scenario manifest is invalid. `problems` lists every finding."""

    def __init__(self, path: Path, problems: list[str]) -> None:
        self.path = path
        self.problems = problems
        super().__init__(f"{path}: " + "; ".join(problems))


@dataclass(frozen=True)
class PlaneExpectation:
    """What a variant's plane map has to look like. `None` means not checked."""

    requires_libpython: bool | None = None
    module_top_level: str | None = None
    min_native: int | None = None
    max_island: int | None = None
    max_demoted: int | None = None
    native: tuple[str, ...] = ()
    island: tuple[str, ...] = ()

    @property
    def declared(self) -> bool:
        return self != PlaneExpectation()


@dataclass(frozen=True)
class Variant:
    """One way of compiling the scenario."""

    name: str
    compile_args: tuple[str, ...] = ()
    # A cross target (a name or triple of the receipt target matrix), or None
    # for a host build.
    target: str | None = None
    planes: PlaneExpectation = PlaneExpectation()


@dataclass(frozen=True)
class Scenario:
    """A validated scenario. Every path is absolute."""

    root: Path
    name: str
    description: str
    source: Path
    # The entry, relative to the source tree.
    entry: str
    lock: Path | None
    network: bool
    iterations: int
    timeout: float
    compile_timeout: float
    args: tuple[str, ...]
    stdin: Path | None
    files: tuple[Path, ...]
    env: tuple[tuple[str, str], ...]
    oracle_command: tuple[str, ...]
    expected_stdout: Path
    expected_stderr: Path | None
    expected_exit_code: int
    # A directory of already staged, locked dependency artifacts.
    dependency_site: Path | None
    variants: tuple[Variant, ...]

    @property
    def manifest(self) -> Path:
        return self.root / MANIFEST_NAME


def load_scenario(directory: Path) -> Scenario:
    """Load and validate the scenario in `directory`."""

    root = directory.resolve()
    path = root / MANIFEST_NAME
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ManifestError(path, [f"cannot read the manifest: {error.strerror}"]) from error
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ManifestError(path, [f"not valid TOML: {error}"]) from error
    return _Loader(root).load(raw)


class _Loader:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.problems: list[str] = []

    def load(self, raw: dict[str, Any]) -> Scenario:
        self._unknown(raw, _TOP_KEYS, "manifest")
        if type(raw.get("schema")) is not int or raw.get("schema") != MANIFEST_SCHEMA:
            self.problems.append(f"schema must be {MANIFEST_SCHEMA}")
        name = self._string(raw, "name", "manifest", required=True)
        if name and not _NAME.fullmatch(name):
            self.problems.append(f"name {name!r} must match {_NAME.pattern}")
        description = self._string(raw, "description", "manifest")
        source = self._path(self._string(raw, "source", "manifest", required=True), "source", directory=True)
        entry = self._string(raw, "entry", "manifest", required=True)
        if source is not None and entry:
            self._entry(source, entry)
        lock = self._path(self._string(raw, "lock", "manifest"), "lock")
        network = raw.get("network", False)
        if not isinstance(network, bool):
            self.problems.append("manifest.network must be a boolean")
        iterations = self._integer(raw, "iterations", "manifest", default=DEFAULT_ITERATIONS, minimum=1)
        timeout = self._seconds(raw, "timeout", DEFAULT_TIMEOUT)
        compile_timeout = self._seconds(raw, "compile_timeout", DEFAULT_COMPILE_TIMEOUT)

        inputs = self._table(raw, "inputs", {"args", "stdin", "files", "env"})
        args = self._strings(inputs, "args", "inputs")
        stdin = self._path(self._string(inputs, "stdin", "inputs"), "inputs.stdin")
        files = []
        for item in self._strings(inputs, "files", "inputs"):
            resolved = self._path(item, "inputs.files")
            if resolved is not None:
                files.append(resolved)
        basenames = [file.name for file in files]
        if len(basenames) != len(set(basenames)):
            self.problems.append("inputs.files has two files with the same name")
        env = self._env(inputs)

        oracle = self._table(raw, "oracle", {"command"})
        command = self._strings(oracle, "command", "oracle") or ("{python}", "{entry}")
        if command[0] != "{python}":
            self.problems.append("oracle.command must start with '{python}', the pinned oracle")

        expected = self._table(raw, "expected", {"stdout", "stderr", "exit_code"})
        stdout = self._path(self._string(expected, "stdout", "expected", required=True), "expected.stdout")
        stderr = self._path(self._string(expected, "stderr", "expected"), "expected.stderr")
        exit_code = self._integer(expected, "exit_code", "expected", default=0, minimum=0)

        dependencies = self._table(raw, "dependencies", {"site"})
        site = self._path(self._string(dependencies, "site", "dependencies"), "dependencies.site", directory=True)
        if site is not None and lock is None:
            self.problems.append("dependencies.site needs a lock")

        variants = self._variants(raw.get("variants"))

        if self.problems or source is None or stdout is None:
            raise ManifestError(self.root / MANIFEST_NAME, self.problems)
        return Scenario(
            root=self.root,
            name=name,
            description=description,
            source=source,
            entry=entry,
            lock=lock,
            network=network,
            iterations=iterations,
            timeout=timeout,
            compile_timeout=compile_timeout,
            args=args,
            stdin=stdin,
            files=tuple(files),
            env=env,
            oracle_command=command,
            expected_stdout=stdout,
            expected_stderr=stderr,
            expected_exit_code=exit_code,
            dependency_site=site,
            variants=variants,
        )

    def _variants(self, raw: Any) -> tuple[Variant, ...]:
        if not isinstance(raw, list) or not raw:
            self.problems.append("variants must be a non-empty array of tables")
            return ()
        variants: list[Variant] = []
        seen: set[str] = set()
        for index, item in enumerate(raw):
            where = f"variants[{index}]"
            if not isinstance(item, dict):
                self.problems.append(f"{where} is not a table")
                continue
            self._unknown(item, _VARIANT_KEYS, where)
            name = self._string(item, "name", where, required=True)
            if name and not _NAME.fullmatch(name):
                self.problems.append(f"{where}.name {name!r} must match {_NAME.pattern}")
            if name in seen:
                self.problems.append(f"variant {name!r} appears twice")
            seen.add(name)
            args = self._strings(item, "compile", where)
            for arg in args:
                flag = arg.split("=", 1)[0]
                if flag in OWNED_FLAGS or (arg.startswith("-o") and not arg.startswith("--")):
                    self.problems.append(f"{where}.compile may not set {arg!r}: the harness owns that flag")
            target = self._string(item, "target", where) or None
            planes = self._planes(item, f"{where}.planes")
            variants.append(Variant(name=name, compile_args=args, target=target, planes=planes))
        return tuple(variants)

    def _planes(self, variant: dict[str, Any], where: str) -> PlaneExpectation:
        raw = variant.get("planes", {})
        if not isinstance(raw, dict):
            self.problems.append(f"{where} is not a table")
            return PlaneExpectation()
        self._unknown(raw, _PLANE_KEYS, where)
        requires = raw.get("requires_libpython")
        if requires is not None and not isinstance(requires, bool):
            self.problems.append(f"{where}.requires_libpython must be a boolean")
        top = raw.get("module_top_level")
        if top is not None and top not in PLANES:
            self.problems.append(f"{where}.module_top_level must be one of {PLANES}")
        counts = {
            key: self._integer(raw, key, where, default=0, minimum=0) if key in raw else None
            for key in ("min_native", "max_island", "max_demoted")
        }
        return PlaneExpectation(
            requires_libpython=requires,
            module_top_level=top,
            native=self._strings(raw, "native", where),
            island=self._strings(raw, "island", where),
            **counts,
        )

    def _entry(self, source: Path, entry: str) -> None:
        target = (source / entry).resolve()
        if Path(entry).is_absolute() or not target.is_relative_to(source):
            self.problems.append("entry must be a relative path inside the source tree")
        elif not target.exists():
            self.problems.append(f"entry {entry!r} does not exist in the source tree")

    def _path(self, value: str, where: str, *, directory: bool = False) -> Path | None:
        """A scenario-relative path that exists and stays inside the scenario."""

        if not value:
            return None
        target = (self.root / value).resolve()
        if Path(value).is_absolute() or not target.is_relative_to(self.root):
            self.problems.append(f"{where} must be a relative path inside the scenario directory")
            return None
        if directory and not target.is_dir():
            self.problems.append(f"{where} {value!r} is not a directory")
            return None
        if not directory and not target.is_file():
            self.problems.append(f"{where} {value!r} is not a file")
            return None
        return target

    def _unknown(self, table: dict[str, Any], known: set[str], where: str) -> None:
        for key in sorted(set(table) - known):
            self.problems.append(f"{where} has an unknown key {key!r}")

    def _table(self, raw: dict[str, Any], key: str, known: set[str]) -> dict[str, Any]:
        value = raw.get(key, {})
        if not isinstance(value, dict):
            self.problems.append(f"{key} is not a table")
            return {}
        self._unknown(value, known, key)
        return value

    def _string(self, table: dict[str, Any], key: str, where: str, *, required: bool = False) -> str:
        value = table.get(key)
        if value is None:
            if required:
                self.problems.append(f"{where}.{key} is required")
            return ""
        if not isinstance(value, str) or not value:
            self.problems.append(f"{where}.{key} must be a non-empty string")
            return ""
        return value

    def _strings(self, table: dict[str, Any], key: str, where: str) -> tuple[str, ...]:
        value = table.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            self.problems.append(f"{where}.{key} must be an array of strings")
            return ()
        return tuple(value)

    def _integer(self, table: dict[str, Any], key: str, where: str, *, default: int, minimum: int) -> int:
        value = table.get(key, default)
        if type(value) is not int or value < minimum:
            self.problems.append(f"{where}.{key} must be an integer of at least {minimum}")
            return default
        return value

    def _seconds(self, table: dict[str, Any], key: str, default: float) -> float:
        value = table.get(key, default)
        if type(value) not in (int, float) or not value > 0:
            self.problems.append(f"manifest.{key} must be a positive number of seconds")
            return default
        return float(value)

    def _env(self, inputs: dict[str, Any]) -> tuple[tuple[str, str], ...]:
        value = inputs.get("env", {})
        if not isinstance(value, dict) or not all(isinstance(item, str) for item in value.values()):
            self.problems.append("inputs.env must be a table of strings")
            return ()
        for key in sorted(set(value) & set(FORBIDDEN_ENV)):
            self.problems.append(f"inputs.env may not set {key}: it can expose host packages")
        return tuple(sorted(value.items()))
