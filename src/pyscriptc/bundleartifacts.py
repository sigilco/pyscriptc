# SPDX-License-Identifier: Apache-2.0
"""Locked wheel artifacts for a bundle target: selection, verification, manifest (issue #1461).

Island bundle packaging asks a different question than the `deps` lanes: which
exact locked wheel can the bundle runtime load. The answer comes from a PEP 751
lock and a `BundleTarget`, never from the compiler host.

- `select_wheels` is pure: no network and no filesystem. The PEP 751 install
  algorithm is `packaging.pylock.Pylock.select`, run with the target's tags and
  marker environment.
- `fetch_artifacts` reads each wheel through the `deps` sha256 blob cache and
  verifies the bytes (`verify_wheel`): lock hash and size, safe members, the
  complete RECORD and the distribution identity.
- `resolve_manifest` does both and returns the versioned `ArtifactManifest`.
- `load_wheel` hands a stager the verified bytes of one manifest entry.

An sdist is never built. A package without a compatible wheel is refused
(`PS3106`), a target that cannot answer a marker is `PS3105`, and bytes that
fail verification are `PS3101`. Schema and rules:
`.agents/docs/spec/bundle-artifacts.md`.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import tomllib
import zipfile
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.markers import Marker, UndefinedComparison, UndefinedEnvironmentName
from packaging.pylock import Package, PackageWheel, Pylock, PylockSelectError, PylockValidationError
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from pyscriptc import deps
from pyscriptc.bundletarget import HOST_ONLY_MARKERS, BundleTarget, BundleTargetError
from pyscriptc.errors import SpikeError
from pyscriptc.tacc import tacc, tget, thas, tset

# boxed:begin
ARTIFACT_CODE = "PS3106"
MANIFEST_SCHEMA = "pyscriptc.bundle-artifacts"
MANIFEST_VERSION = 1

_EXTENSION_MODULE_SUFFIXES = (".so", ".pyd")
_LISTED_TAGS = 12

_STRING = r""""[^"]*"|'[^']*'"""
_OPERATOR = r"===|==|!=|~=|<=|>=|<|>|not in|in"
_HOST_ONLY = "|".join(HOST_ONLY_MARKERS)
#: One comparison against a host-only variable, or else a whole string literal
#: (consumed so text inside quotes is never read as a comparison).
_HOST_ATOM = re.compile(
    rf"(?P<atom>\b(?:{_HOST_ONLY})\s+(?:{_OPERATOR})\s+(?:{_STRING})"
    rf"|(?:{_STRING})\s+(?:{_OPERATOR})\s+(?:{_HOST_ONLY})\b)"
    rf"|(?P<string>{_STRING})"
)
_ALWAYS = 'python_version >= "0"'
_NEVER = 'python_version < "0"'

#: The compiler's own build toolchain. ziglang only ever runs on the compile
#: host (the zig units are compiled into the runtime objects before a bundle
#: exists); it is never part of an application's runtime closure, and its
#: wheels carry their own platform floor (macosx_13_0) that would otherwise
#: fail target selection or bloat every island bundle by hundreds of MB.
_HOST_TOOLCHAIN = frozenset({"ziglang"})


class ArtifactError(SpikeError):
    def __init__(self, message: str) -> None:
        super().__init__(ARTIFACT_CODE, message)


@dataclass(frozen=True)
class SelectedWheel:
    """One locked wheel chosen for the target, not yet fetched or verified."""

    distribution: str
    version: str
    filename: str
    #: The lock's `url`, else its `path`. It stays out of the manifest: an
    #: index URL can carry credentials.
    url: str
    sha256: str
    #: The wheel size the lock records, None when it records none.
    size: int | None
    #: The best tag of the wheel that the target loads.
    tag: str
    marker: str | None


@dataclass(frozen=True)
class Artifact:
    """One verified wheel of the manifest."""

    distribution: str
    version: str
    filename: str
    sha256: str
    tag: str
    marker: str | None
    size: int
    uncompressed_size: int
    import_names: tuple[str, ...]
    #: True when the wheel is purelib and ships no extension module.
    pure: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "distribution": self.distribution,
            "version": self.version,
            "filename": self.filename,
            "sha256": self.sha256,
            "tag": self.tag,
            "marker": self.marker,
            "size": self.size,
            "uncompressedSize": self.uncompressed_size,
            "importNames": list(self.import_names),
            "pure": self.pure,
        }


@dataclass(frozen=True)
class ArtifactManifest:
    """What a bundle carries: the target, the lock it came from and its wheels."""

    target: BundleTarget
    lock_sha256: str
    artifacts: tuple[Artifact, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": MANIFEST_SCHEMA,
            "schemaVersion": MANIFEST_VERSION,
            "target": self.target.to_dict(),
            "lockSha256": self.lock_sha256,
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
        }

    def to_json(self) -> str:
        """The reproducible text form: sorted keys, one trailing newline."""
        return json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n"


# ---------------------------------------------------------------- selection


def _host_reads(marker: str) -> list[str]:
    """The host-only variables a marker names, string literals aside."""
    return re.findall(rf"\b(?:{_HOST_ONLY})\b", re.sub(_STRING, "", marker))


def _settle_marker(marker: str, environment: Mapping[str, Any], target: BundleTarget) -> str:
    """`marker`, or its constant value when it names a host-only variable to no effect.

    A universal lock guards macOS releases behind `sys_platform == "darwin"`,
    so naming `platform_release` is not yet a dependency on it. Markers have no
    negation: when forcing every host-only comparison true and forcing every one
    false give the same answer, the marker does not depend on them.
    """
    read = _host_reads(marker)
    if not read:
        return marker
    forced = [
        _HOST_ATOM.sub(lambda m, constant=constant: constant if tacc(m, "atom") else tacc(m, "string"), marker)
        for constant in (_ALWAYS, _NEVER)
    ]
    # A name left over is a comparison that cannot be forced (variable to variable).
    if not _host_reads(forced[1]):
        try:
            answers = {Marker(one).evaluate(environment, context="lock_file") for one in forced}
        except (UndefinedComparison, UndefinedEnvironmentName) as exc:
            raise ArtifactError(f"cannot evaluate marker {marker!r} for {target.platform}: {exc}") from exc
        if len(answers) == 1:
            return _ALWAYS if answers.pop() else _NEVER
    raise BundleTargetError(
        f"bundle target {target.platform} does not declare `{read[0]}`, and the lock marker {marker!r} depends on it"
    )


def _parse_lock(data: Mapping[str, Any]) -> Pylock:
    try:
        return Pylock.from_dict(data)
    except PylockValidationError as exc:
        raise ArtifactError(f"invalid pylock: {exc}") from exc


def _no_wheel(package: Package) -> str:
    """Why one locked package has nothing the target can take."""
    label = f"{package.name} {package.version}" if package.version else str(package.name)
    for kind in ("vcs", "directory", "archive"):
        if getattr(package, kind) is not None:
            return f"{label} is locked from a {kind} source, not a wheel"
    sdist = "; its sdist is never built" if package.sdist is not None else ""
    if not package.wheels:
        return f"{label} locks no wheel{sdist}"
    tags = sorted({"-".join(wheel.filename[: -len(".whl")].split("-")[-3:]) for wheel in package.wheels})
    listed = ", ".join(tags[:_LISTED_TAGS])
    if len(tags) > _LISTED_TAGS:
        listed += f" and {len(tags) - _LISTED_TAGS} more"
    return f"{label} locks only wheels tagged {listed}{sdist}"


def _listing(reasons: Sequence[str]) -> str:
    return "".join(f"\n  {reason}" for reason in reasons)


def _selected(package: Package, wheel: PackageWheel, priority: Mapping[Any, int], marker: str | None) -> SelectedWheel:
    _, version, _, tags = parse_wheel_filename(wheel.filename)
    sha256 = tget(wheel.hashes, "sha256")
    if not sha256:
        raise ArtifactError(f"{package.name}: {wheel.filename} has no sha256 hash in the lock")
    best = min((tag for tag in tags if tag in priority), key=priority.__getitem__)
    return SelectedWheel(
        distribution=str(package.name),
        version=str(package.version or version),
        filename=wheel.filename,
        url=wheel.url or wheel.path or "",
        sha256=sha256.lower(),
        size=wheel.size,
        tag=str(best),
        marker=marker,
    )


def select_wheels(
    lock_text: str,
    target: BundleTarget,
    *,
    extras: Collection[str] = (),
    dependency_groups: Collection[str] | None = None,
) -> list[SelectedWheel]:
    """The wheel to install for each locked package that applies to `target`.

    `dependency_groups=None` selects the lock's default groups. The result is
    sorted by distribution name. Nothing is read or fetched.
    """
    try:
        data = tomllib.loads(lock_text)
    except tomllib.TOMLDecodeError as exc:
        raise ArtifactError(f"invalid pylock TOML: {exc}") from exc
    # An empty resolution (`pyscriptc deps` with no requirement) writes no table.
    data.setdefault("packages", [])
    # The compile host's toolchain never rides in a bundle: zig only runs at
    # compile time, its wheels carry their own platform floor (macosx_13_0)
    # that would fail target selection, and shipping it would bloat every
    # island bundle by hundreds of megabytes.
    data["packages"] = [row for row in tacc(data, "packages") if row.get("name") not in _HOST_TOOLCHAIN]
    written = _parse_lock(data)
    environment = target.marker_environment()
    groups = (written.default_groups or []) if dependency_groups is None else dependency_groups
    lock_environment = {**environment, "extras": frozenset(extras), "dependency_groups": frozenset(groups)}
    # Settle the host-only markers in the raw table, then parse what the target can answer.
    if written.environments:
        tset(data, "environments", [_settle_marker(str(m), lock_environment, target) for m in written.environments])
    for row, package in zip(tacc(data, "packages"), written.packages, strict=True):
        if package.marker is not None:
            tset(row, "marker", _settle_marker(str(package.marker), lock_environment, target))
    lock = _parse_lock(data)
    markers = {
        id(package): None if original.marker is None else str(original.marker)
        for package, original in zip(lock.packages, written.packages, strict=True)
    }
    tags = target.wheel_tags()
    priority = {tag: rank for rank, tag in enumerate(tags)}
    try:
        chosen = list(
            lock.select(environment=environment, tags=tags, extras=extras, dependency_groups=dependency_groups)
        )
    except PylockSelectError as exc:
        # The library stops at the first package; name every one without a wheel.
        reasons = [
            _no_wheel(package)
            for package in lock.packages
            if (package.marker is None or package.marker.evaluate(lock_environment, context="lock_file"))
            and package.wheels
            and not any(parse_wheel_filename(w.filename)[3] & priority.keys() for w in package.wheels)
        ]
        raise ArtifactError(
            f"cannot select from the lock for bundle target {target.describe()}: {exc}{_listing(reasons)}"
        ) from exc
    except (UndefinedComparison, UndefinedEnvironmentName) as exc:
        raise ArtifactError(f"cannot evaluate a lock marker for {target.platform}: {exc}") from exc
    found: list[SelectedWheel] = []
    refused: list[str] = []
    for package, source in chosen:
        if isinstance(source, PackageWheel):
            found.append(_selected(package, source, priority, markers[id(package)]))
        else:
            refused.append(_no_wheel(package))
    if refused:
        raise ArtifactError(f"no compatible locked wheel for bundle target {target.describe()}:{_listing(refused)}")
    return sorted(found, key=lambda wheel: wheel.distribution)


# ---------------------------------------------------------------- verification


def _check_contents(archive: zipfile.ZipFile, wheel: SelectedWheel) -> None:
    """What `deps.inspect_wheel` leaves open: identity, `WHEEL` and a complete RECORD."""
    names = set(archive.namelist())
    (dist_info,) = {n.split("/", 1)[0] for n in names if n.split("/", 1)[0].endswith(".dist-info")}
    name, _, version = dist_info.removesuffix(".dist-info").rpartition("-")
    try:
        same = canonicalize_name(name) == wheel.distribution and Version(version) == Version(wheel.version)
    except InvalidVersion:
        same = False
    if not same:
        raise deps.DepsError(f"{wheel.filename}: {dist_info} is not {wheel.distribution} {wheel.version}")
    if f"{dist_info}/WHEEL" not in names:
        raise deps.DepsError(f"{wheel.filename}: wheel has no WHEEL file")
    record = archive.read(f"{dist_info}/RECORD").decode("utf-8")
    for row in csv.reader(io.StringIO(record)):
        if len(row) > 1 and row[0] and row[1] and row[0] not in names:
            raise deps.DepsError(f"{wheel.filename}: RECORD lists {row[0]}, which the wheel does not carry")


def verify_wheel(wheel: SelectedWheel, data: bytes) -> Artifact:
    """Verify wheel bytes against the selection and describe them. Raises `DepsError`."""
    digest = hashlib.sha256(data).hexdigest()
    if digest != wheel.sha256:
        raise deps.DepsError(f"{wheel.filename}: sha256 {digest} does not match the lock ({wheel.sha256})")
    if wheel.size is not None and len(data) != wheel.size:
        raise deps.DepsError(f"{wheel.filename}: size {len(data)} does not match the lock ({wheel.size})")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            names = [member.filename for member in members]
            if len(set(names)) != len(names):
                raise deps.DepsError(f"{wheel.filename}: wheel carries a duplicate member")
            pure, _ = deps.inspect_wheel(data)
            _check_contents(archive, wheel)
    except zipfile.BadZipFile as exc:
        raise deps.DepsError(f"{wheel.filename}: not a readable wheel archive: {exc}") from exc
    # `top_level.txt` or the RECORD names the packages; a root extension module
    # (`_cffi_backend.cpython-314-darwin.so`) is importable too.
    imports = set(deps._wheel_import_names(data))
    imports.update(n.split(".", 1)[0] for n in names if not thas(n, "/") and n.endswith(_EXTENSION_MODULE_SUFFIXES))
    return Artifact(
        distribution=wheel.distribution,
        version=wheel.version,
        filename=wheel.filename,
        sha256=wheel.sha256,
        tag=wheel.tag,
        marker=wheel.marker,
        size=len(data),
        uncompressed_size=sum(member.file_size for member in members),
        import_names=tuple(sorted(imports)),
        pure=pure,
    )


def fetch_artifacts(wheels: Sequence[SelectedWheel], cache: Path, *, offline: bool = False) -> list[Artifact]:
    """Fetch or reuse each wheel in the sha256 blob cache and verify it.

    `cache` is `deps.cache_root()`. A cached blob needs no network.
    """
    found: list[Artifact] = []
    for wheel in wheels:
        locked = deps.LockedWheel(wheel.url, wheel.sha256, wheel.filename)
        data = deps.fetch_wheel(locked, cache, offline=offline, name=wheel.distribution)
        found.append(verify_wheel(wheel, data))
    return found


def resolve_manifest(
    lock_text: str,
    target: BundleTarget,
    cache: Path,
    *,
    offline: bool = False,
    extras: Collection[str] = (),
    dependency_groups: Collection[str] | None = None,
) -> ArtifactManifest:
    """Select, fetch and verify the wheels of a lock for one bundle target."""
    wheels = select_wheels(lock_text, target, extras=extras, dependency_groups=dependency_groups)
    artifacts = fetch_artifacts(wheels, cache, offline=offline)
    return ArtifactManifest(target, hashlib.sha256(lock_text.encode("utf-8")).hexdigest(), tuple(artifacts))


def load_wheel(artifact: Artifact, cache: Path) -> bytes:
    """The cached bytes of a manifest entry, re-hashed. Never touches the network."""
    locked = deps.LockedWheel("", artifact.sha256, artifact.filename)
    return deps.fetch_wheel(locked, cache, offline=True, name=artifact.distribution)


# boxed:end
