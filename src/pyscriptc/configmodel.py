# SPDX-License-Identifier: Apache-2.0
"""Resolved compiler config model shared by host and browser compile planes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pyscriptc.errors import SpikeError
from pyscriptc.tacc import tacc, tget, thas
from pyscriptc.typinglevels import TypingLevelError, TypingPolicy

CONFIG_CODE = "PS3102"
DEFAULT_LANE = "compile"


class ConfigError(SpikeError):
    def __init__(self, message: str) -> None:
        super().__init__(CONFIG_CODE, message)


def _as_tuple(items: list[str]) -> tuple[str, ...]:
    """The runtime tuple of a name list. The IR models it as a list."""
    return tuple(items)


class Config:
    """The resolved config for one compile, with its origin for messages."""

    origin: Path | None
    source: str  # "pyscriptc.toml" | "pyproject.toml" | "pep723" | "default"
    entry: str | None
    src: tuple[str, ...]
    checker: str | None
    driver: str | None
    target: str | None
    fail_on: str | None
    stub_path: tuple[str, ...]
    ffi: tuple[str, ...]
    trusted_backends: tuple[str, ...]
    dependency_source: str | None
    imports: dict[str, str]
    typing: dict[str, Any]
    # boxed:begin
    fallback: dict[str, Any]
    island: dict[str, Any]
    # boxed:end
    requires_python: str | None
    dependencies: tuple[str, ...]

    def __init__(
        self,
        origin: Path | None = None,
        source: str = "default",
        entry: str | None = None,
        src: tuple[str, ...] | None = None,
        checker: str | None = None,
        driver: str | None = None,
        target: str | None = None,
        fail_on: str | None = None,
        stub_path: tuple[str, ...] | None = None,
        ffi: tuple[str, ...] | None = None,
        trusted_backends: tuple[str, ...] | None = None,
        imports: dict[str, str] | None = None,
        typing: dict[str, Any] | None = None,
        # boxed:begin
        fallback: dict[str, Any] | None = None,
        island: dict[str, Any] | None = None,
        # boxed:end
        requires_python: str | None = None,
        dependencies: tuple[str, ...] | None = None,
        dependency_source: str | None = None,
    ) -> None:
        empty_src: tuple[str, ...] = _as_tuple([])
        self.origin = origin
        self.source = source
        self.entry = entry
        self.src = empty_src if src is None else src
        self.checker = checker
        self.driver = driver
        self.target = target
        self.fail_on = fail_on
        self.stub_path = empty_src if stub_path is None else stub_path
        self.ffi = empty_src if ffi is None else ffi
        self.trusted_backends = empty_src if trusted_backends is None else trusted_backends
        empty_imports: dict[str, str] = {}
        self.imports = empty_imports if imports is None else imports
        empty_typing: dict[str, Any] = {}
        self.typing = empty_typing if typing is None else typing
        # boxed:begin
        empty_fallback: dict[str, Any] = {}
        self.fallback = empty_fallback if fallback is None else fallback
        empty_island: dict[str, Any] = {}
        self.island = empty_island if island is None else island
        # boxed:end
        self.requires_python = requires_python
        self.dependencies = empty_src if dependencies is None else dependencies
        self.dependency_source = dependency_source

    # boxed:begin
    def fallback_definitions(self) -> bool:
        """True when [tool.pyscriptc.fallback] enables per-definition island routing."""
        if isinstance(self.fallback, dict):
            enabled = False
            if thas(self.fallback, "definitions"):
                definitions: bool = tacc(self.fallback, "definitions")
                if definitions:
                    enabled = True
            if thas(self.fallback, "tier"):
                tier: str = tacc(self.fallback, "tier")
                if tier == "cpython":
                    enabled = True
            return enabled
        return False

    def island_embed(self) -> str | None:
        """The `[tool.pyscriptc.island] embed` mode, or None when unset."""

        if isinstance(self.island, dict):
            if thas(self.island, "embed"):
                value: str = tacc(self.island, "embed")
                table = "pyscriptc.island" if self.source == "pyscriptc.toml" else "tool.pyscriptc.island"
                if value != "host" and value != "bundle" and value != "auto":
                    raise ConfigError(f"{table}.embed must be one of host|bundle|auto, got {value!r}")
                return str(value)
        return None

    def island_allow_host_libpython(self) -> bool:
        """True when `[tool.pyscriptc.island] allow_host_libpython` is set.

        The post-link audit (issue #1247) refuses a binary that links the
        build host's libpython; the config key is the project-level way to
        accept that link (the CLI flag is `--allow-host-libpython`).
        """
        if isinstance(self.island, dict):
            if thas(self.island, "allow_host_libpython"):
                allowed: bool = tacc(self.island, "allow_host_libpython")
                return bool(allowed)
        return False

    def island_stdlib(self) -> str | None:
        """The `[tool.pyscriptc.island] stdlib` trim, or None when unset."""

        if isinstance(self.island, dict):
            if thas(self.island, "stdlib"):
                value: str = tacc(self.island, "stdlib")
                table = "pyscriptc.island" if self.source == "pyscriptc.toml" else "tool.pyscriptc.island"
                if value != "safe" and value != "minimal":
                    raise ConfigError(f"{table}.stdlib must be one of safe|minimal, got {value!r}")
                return str(value)
        return None

    def island_engine(self) -> str | None:
        """The `[tool.pyscriptc.island] engine` selection, or None when unset."""
        # boxed:begin
        if isinstance(self.island, dict):
            if thas(self.island, "engine"):
                value = tacc(self.island, "engine")
                if not isinstance(value, str) or not value.strip():
                    table = "pyscriptc.island" if self.source == "pyscriptc.toml" else "tool.pyscriptc.island"
                    raise ConfigError(f"{table}.engine must be a non-empty string, got {value!r}")
                return str(value)
        return None
        # boxed:end

    # boxed:end

    def typing_policy(self) -> TypingPolicy:
        """The typing policy of the project (issue #1315).

        The `[tool.pyscriptc.typing]` table holds the project default
        (`mode`, one of the four levels) and one glob list per level. The
        globs are paths relative to the config file's directory, so the
        base of the policy is the config origin's directory; with no
        origin (the default config) the base is None and the policy is the
        project mode alone.
        """

        table = self.typing if isinstance(self.typing, dict) else {}
        try:
            return TypingPolicy.from_table(table, self._typing_base())
        except TypingLevelError as exc:
            raise ConfigError(str(exc)) from exc

    def _typing_base(self) -> Path | None:
        return self.origin.parent if self.origin is not None else None

    def lane_for(self, name: str) -> tuple[str, str]:
        """(lane, matched key) for an imported top-level name."""
        return lane_for(name, self.imports)

    def _resolve(self, paths: tuple[str, ...]) -> tuple[Path, ...]:
        base: Path = self.origin.parent if self.origin is not None else Path.cwd()
        out: list[Path] = []
        for p in paths:
            out.append((base / p).resolve())
        return tuple(out)

    @property
    def stub_paths(self) -> tuple[Path, ...]:
        """`stub-path` entries resolved against the config file's directory."""
        return self._resolve(self.stub_path)

    @property
    def ffi_manifests(self) -> tuple[Path, ...]:
        """`ffi` manifest paths resolved against the config file's directory."""
        return self._resolve(self.ffi)

    def dependency_lanes(self) -> dict[str, str]:
        """Lane of each PEP 723 dependency, keyed by requirement string."""
        if not self.dependencies:
            return {}
        from pyscriptc.config import dependency_lanes

        return dependency_lanes(self.dependencies, self.imports)

    def island_imports(self) -> list[str]:
        """Import names the policy table routes to the island, sorted."""
        names: set[str] = set()
        for name, lane in self.imports.items():
            if lane == "island" and name != "*":
                names.add(name)
                names.add(name.replace("-", "_"))
        names_list: list[str] = []
        for n in names:
            names_list.append(n)
        out: list[str] = sorted(names_list)
        return out

    def wildcard_island(self) -> bool:
        """True when `* = "island"` makes every unlisted import island-bound."""
        return tget(self.imports, "*") == "island"

    def native_pinned_imports(self) -> list[str]:
        """Import names an explicit policy pins off the island lane.

        N2 (issue #1308): an import outside the closed table routes to the
        island by default, but a named `compile` (or `replace`, `extern`)
        policy entry is the user's explicit lane and wins over the default.
        The `refuse` lane is not a pin: it stops the compile on its own.
        """

        names: set[str] = set()
        for name, lane in self.imports.items():
            if name == "*" or lane not in ("compile", "replace", "extern"):
                continue
            names.add(name)
            names.add(name.replace("-", "_"))
        return sorted(names)


def lane_for(name: str, imports: dict[str, str]) -> tuple[str, str]:
    """(lane, matched key) for an imported top-level name.

    An exact module name wins over the `*` default; without either, the
    default lane is `compile`.
    """
    if name in imports:
        return imports[name], name
    norm_under = name.replace("-", "_")
    if norm_under in imports:
        return imports[norm_under], norm_under
    norm_hyphen = name.replace("_", "-")
    if norm_hyphen in imports:
        return imports[norm_hyphen], norm_hyphen
    if thas(imports, "*"):
        return tacc(imports, "*"), "*"
    return DEFAULT_LANE, "default"
