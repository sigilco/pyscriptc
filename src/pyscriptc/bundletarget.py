# SPDX-License-Identifier: Apache-2.0
"""The bundle runtime target: what the pinned island runtime can load (issue #1461).

A bundle ships to a machine that is not the compiler host, so wheel tags and
dependency markers are answered from a declared descriptor and never from the
running interpreter. The descriptor is the target part of a runtime lock row
(`runtime.lock.toml`). Tag ordering and tag semantics come from
`packaging.tags`; the only list built here is the Linux platform list, because
`packaging` derives that one from the host libc only.

A descriptor that is missing or unsupported is refused (`PS3105`). Schema and
rules: `.agents/docs/spec/bundle-artifacts.md`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NoReturn

from packaging.tags import Tag, compatible_tags, cpython_tags, mac_platforms

from pyscriptc.errors import SpikeError
from pyscriptc.tacc import tacc, tget, thas, tset

# boxed:begin
BUNDLE_TARGET_CODE = "PS3105"

#: Marker variables a bundle cannot know: they describe the machine the program
#: ends up on, beyond the floor the descriptor declares.
HOST_ONLY_MARKERS = ("platform_release", "platform_version")

#: `platform_machine` for each supported (system, arch).
_MACHINES = {
    ("macos", "arm64"): "arm64",
    ("macos", "x86_64"): "x86_64",
    ("linux", "arm64"): "aarch64",
    ("linux", "x86_64"): "x86_64",
}
#: `sys_platform` and `platform_system` for each system.
_SYSTEMS = {"macos": ("darwin", "Darwin"), "linux": ("linux", "Linux")}
#: libc name to (major version, tag prefix).
_LIBCS = {"glibc": (2, "manylinux"), "musl": (1, "musllinux")}
#: The pre-PEP 600 aliases, each equal to one glibc minor (PEP 599, 571, 513).
_LEGACY_MANYLINUX = {17: "manylinux2014", 12: "manylinux2010", 5: "manylinux1"}
#: The oldest manylinux glibc minor per machine (PEP 513 and PEP 599).
_OLDEST_GLIBC_MINOR = {"x86_64": 5, "aarch64": 17}


class BundleTargetError(SpikeError):
    def __init__(self, message: str) -> None:
        super().__init__(BUNDLE_TARGET_CODE, message)


def _version_pair(value: str | None) -> tuple[int, int] | None:
    if value is None:
        return None
    match = re.fullmatch(r"(\d+)\.(\d+)", value)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


@dataclass(frozen=True)
class BundleTarget:
    """The runtime a bundle carries, and the oldest machine it must run on.

    `macos_floor` is the oldest macOS release; `libc` and `libc_floor` are the
    Linux C library and its oldest version. A wheel that needs more than the
    floor is not compatible. Every construction validates, so an instance is
    always a supported target.
    """

    platform: str
    implementation: str
    python_version: str
    abi: str
    system: str
    arch: str
    macos_floor: str | None = None
    libc: str | None = None
    libc_floor: str | None = None

    def __post_init__(self) -> None:
        if self.implementation != "cpython":
            self._refuse(f"`implementation` {self.implementation!r} is not supported (only 'cpython')")
        if re.fullmatch(r"3\.\d+\.\d+", self.python_version) is None:
            self._refuse(f"`python_version` {self.python_version!r} is not a full CPython version like '3.14.9'")
        interpreter = self.interpreter
        if self.abi not in (interpreter, f"{interpreter}t"):
            self._refuse(f"`abi` {self.abi!r} does not belong to {interpreter} (expected it, or {interpreter}t)")
        if (self.system, self.arch) not in _MACHINES:
            self._refuse(f"`system` {self.system!r} with `arch` {self.arch!r} is not supported")
        if self.system == "macos":
            if _version_pair(self.macos_floor) is None:
                self._refuse("`macos_floor` is missing or not a version like '11.0'")
            if self.libc is not None or self.libc_floor is not None:
                self._refuse("a macOS target declares no `libc` or `libc_floor`")
            return
        if self.macos_floor is not None:
            self._refuse("a Linux target declares no `macos_floor`")
        if self.libc not in _LIBCS:
            self._refuse(f"`libc` is missing or not one of {', '.join(sorted(_LIBCS))}")
        floor = _version_pair(self.libc_floor)
        if floor is None or floor[0] != _LIBCS[self.libc][0]:
            self._refuse(f"`libc_floor` is missing or not a {self.libc} {_LIBCS[self.libc][0]}.x version")
        elif self.libc == "glibc" and floor[1] < _OLDEST_GLIBC_MINOR[self.machine]:
            self._refuse(f"`libc_floor` {self.libc_floor} is older than any manylinux tag for {self.machine}")

    def _refuse(self, reason: str) -> NoReturn:
        raise BundleTargetError(f"bundle target {self.platform}: {reason}")

    @property
    def python_minor(self) -> tuple[int, int]:
        major, minor = self.python_version.split(".")[:2]
        return int(major), int(minor)

    @property
    def interpreter(self) -> str:
        major, minor = self.python_minor
        return f"cp{major}{minor}"

    @property
    def free_threaded(self) -> bool:
        return self.abi.endswith("t")

    @property
    def machine(self) -> str:
        return _MACHINES[(self.system, self.arch)]

    def platform_tags(self) -> tuple[str, ...]:
        """The platform tags the target loads, most specific first.

        A bare `linux_<machine>` tag is left out on purpose: it promises
        nothing about the libc, so such a wheel cannot ship to another machine.
        """
        if self.system == "macos":
            return tuple(mac_platforms(_version_pair(self.macos_floor), self.arch))
        libc = str(self.libc)
        major, prefix = _LIBCS[libc]
        floor = _version_pair(self.libc_floor)
        assert floor is not None  # validated on construction
        oldest = _OLDEST_GLIBC_MINOR[self.machine] if libc == "glibc" else 0
        found: list[str] = []
        for minor in range(floor[1], oldest - 1, -1):
            found.append(f"{prefix}_{major}_{minor}_{self.machine}")
            if libc == "glibc" and minor in _LEGACY_MANYLINUX:
                found.append(f"{_LEGACY_MANYLINUX[minor]}_{self.machine}")
        return tuple(found)

    def wheel_tags(self) -> tuple[Tag, ...]:
        """Every wheel tag the target loads, best first (the installer ordering)."""
        platforms = self.platform_tags()
        python = self.python_minor
        native = cpython_tags(python, abis=[self.abi], platforms=platforms)
        generic = compatible_tags(python, interpreter=self.interpreter, platforms=platforms)
        return (*native, *generic)

    def marker_environment(self) -> dict[str, str]:
        """Every PEP 508 environment variable, answered for the target.

        The set is complete on purpose: `packaging` fills a variable the caller
        omits from the running interpreter. The host-only variables are empty
        and a marker that depends on one is refused before evaluation.
        """
        sys_platform, platform_system = _SYSTEMS[self.system]
        major, minor = self.python_minor
        environment = {
            "implementation_name": self.implementation,
            "implementation_version": self.python_version,
            "os_name": "posix",
            "platform_machine": self.machine,
            "platform_python_implementation": "CPython",
            "platform_system": platform_system,
            "python_full_version": self.python_version,
            "python_version": f"{major}.{minor}",
            "sys_platform": sys_platform,
        }
        for name in HOST_ONLY_MARKERS:
            tset(environment, name, "")
        return environment

    def describe(self) -> str:
        floor = f"macOS >= {self.macos_floor}" if self.system == "macos" else f"{self.libc} >= {self.libc_floor}"
        return f"{self.platform} (CPython {self.python_version}, ABI {self.abi}, {floor})"

    def to_dict(self) -> dict[str, Any]:
        """The manifest's `target` object."""
        return {
            "platform": self.platform,
            "implementation": self.implementation,
            "pythonVersion": self.python_version,
            "abi": self.abi,
            "freeThreaded": self.free_threaded,
            "system": self.system,
            "arch": self.arch,
            "macosFloor": self.macos_floor,
            "libc": self.libc,
            "libcFloor": self.libc_floor,
        }


def target_from_lock(lock: Mapping[str, Any], platform_key: str) -> BundleTarget:
    """The target of one runtime lock row (`embed.read_lock()` gives the mapping).

    The lock's `cpython` key names the version; the row declares the rest.
    """
    version = tget(lock, "cpython")
    runtime = tget(lock, "runtime")
    if not isinstance(version, str) or not isinstance(runtime, Mapping):
        raise BundleTargetError("the runtime lock has no `cpython` version or no `runtime` table")
    rows = runtime.get(version)
    if not isinstance(rows, Mapping) or platform_key not in rows:
        known = ", ".join(sorted(rows)) if isinstance(rows, Mapping) else ""
        raise BundleTargetError(
            f"no bundle target descriptor for {platform_key} with CPython {version} "
            f"(described platforms: {known or 'none'})"
        )
    row = rows[platform_key]
    required: dict[str, str] = {}
    for key in ("implementation", "abi", "system", "arch"):
        if not thas(row, key):
            raise BundleTargetError(f'runtime lock row runtime."{version}".{platform_key} is missing `{key}`')
        tset(required, key, str(tacc(row, key)))
    return BundleTarget(
        platform=platform_key,
        python_version=version,
        macos_floor=tget(row, "macos_floor"),
        libc=tget(row, "libc"),
        libc_floor=tget(row, "libc_floor"),
        **required,
    )


# boxed:end
