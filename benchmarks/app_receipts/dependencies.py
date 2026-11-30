# SPDX-License-Identifier: Apache-2.0
"""Where a scenario's dependencies come from.

The harness does not resolve, download, verify or stage dependency
artifacts. It consumes the result through `DependencyProvider`: a provider
hands back the directories the oracle imports from, plus whatever the
compile or the run needs to find the same locked artifacts. A staging
pipeline plugs in by implementing that one method.

The built-in provider reads a directory that is already staged and checks
it against the scenario's lock: every importable entry has to belong to a
distribution the lock names at that version. The host's site-packages is
never a source.
"""

from __future__ import annotations

import csv
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.parser import HeaderParser
from pathlib import Path
from typing import Protocol

from benchmarks.app_receipts.manifest import Scenario


class DependencyError(Exception):
    """The dependencies of a scenario could not be prepared."""


@dataclass(frozen=True)
class PreparedDependencies:
    """What a provider hands to the harness."""

    provider: str
    # Directories the oracle imports from, in `sys.path` order.
    site_dirs: tuple[Path, ...] = ()
    # `(name, version)` of every distribution in those directories.
    distributions: tuple[tuple[str, str], ...] = ()
    # Extra compiler arguments and environment, so the compile reads the
    # same artifacts.
    compile_args: tuple[str, ...] = ()
    compile_env: Mapping[str, str] = field(default_factory=dict)
    # Extra environment for the artifact's runs. Empty by default: a bundle
    # carries its own dependencies. The harness puts the prepared site on a
    # host-linked file artifact's PYTHONPATH when it has no dependency tree.
    run_env: Mapping[str, str] = field(default_factory=dict)


class DependencyProvider(Protocol):
    """The extension point for dependency artifacts."""

    def prepare(self, scenario: Scenario, workdir: Path) -> PreparedDependencies:
        """Prepare the scenario's dependencies, or raise `DependencyError`."""


class NoDependencies:
    """A scenario that imports nothing beyond the standard library."""

    def prepare(self, scenario: Scenario, workdir: Path) -> PreparedDependencies:
        return PreparedDependencies(provider="none")


@dataclass(frozen=True)
class LockedSiteDirectory:
    """An already staged site directory, checked against the scenario's lock.

    The check is membership (names and versions), not integrity: hash and
    RECORD verification belong to whatever staged the directory.
    """

    site: Path

    def prepare(self, scenario: Scenario, workdir: Path) -> PreparedDependencies:
        if scenario.lock is None:
            raise DependencyError("a dependency site directory needs the scenario to declare a lock")
        if not self.site.is_dir():
            raise DependencyError("the dependency site directory does not exist")
        locked = locked_distributions(scenario.lock)
        distributions: list[tuple[str, str]] = []
        claimed: set[str] = set()
        for info in sorted(self.site.glob("*.dist-info")):
            name, version = read_distribution(info)
            if (name, version) not in locked:
                raise DependencyError(f"{name} {version} is in the site directory but not in the lock")
            distributions.append((name, version))
            claimed.add(info.name)
            claimed.update(_record_roots(info / "RECORD"))
        stray = sorted(
            entry.name for entry in self.site.iterdir() if entry.name not in claimed and entry.name != "__pycache__"
        )
        if stray:
            raise DependencyError(f"no locked distribution records these site entries: {', '.join(stray)}")
        return PreparedDependencies(
            provider="locked-site-directory",
            site_dirs=(self.site.resolve(),),
            distributions=tuple(distributions),
        )


def normalize(name: str) -> str:
    """The PEP 503 form of a distribution name."""

    return re.sub(r"[-_.]+", "-", name).lower()


def locked_distributions(lock: Path) -> set[tuple[str, str]]:
    """`(name, version)` pairs of a `pylock.toml` or a `uv.lock`."""

    try:
        data = tomllib.loads(lock.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise DependencyError(f"the lock {lock.name} is not readable TOML: {error}") from error
    packages = data.get("packages", data.get("package"))
    if not isinstance(packages, list):
        raise DependencyError(f"the lock {lock.name} has no package list (pylock.toml or uv.lock expected)")
    found: set[tuple[str, str]] = set()
    for package in packages:
        if isinstance(package, dict) and "name" in package and "version" in package:
            found.add((normalize(str(package["name"])), str(package["version"])))
    return found


def read_distribution(info: Path) -> tuple[str, str]:
    """The name and version a `*.dist-info` directory declares."""

    try:
        headers = HeaderParser().parsestr((info / "METADATA").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise DependencyError(f"{info.name} has no readable METADATA") from error
    name, version = headers.get("Name"), headers.get("Version")
    if not name or not version:
        raise DependencyError(f"{info.name} METADATA names no distribution and version")
    return normalize(name), version


def _record_roots(record: Path) -> set[str]:
    """The top-level names a wheel RECORD lists."""

    if not record.is_file():
        return set()
    try:
        with record.open(encoding="utf-8", newline="") as handle:
            return {row[0].split("/", 1)[0] for row in csv.reader(handle) if row}
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        raise DependencyError(f"{record.parent.name} has an unreadable RECORD") from error
