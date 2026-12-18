# SPDX-License-Identifier: Apache-2.0
"""Wheel-install layout staging for island bundles (issue #1462).

`stage_artifacts` installs the exact verified wheel blobs an
`ArtifactManifest` names into a bundle's `site-packages`, without running
an installer, a hook or a build backend: zip members are staged by
the wheel layout rules for `purelib`/`platlib`, keeping `.dist-info` so
license staging and `importlib.metadata` keep working, and the staged
result lands atomically under the bundle.

Every failure is fail-closed: a wheel's hash is re-verified on load, its
members are checked for traversal and for `.data` schemes outside
`purelib`/`platlib` before a byte is written, and a wheel whose tag does
not match the bundle target refuses with `PS3107` rather than staging a
payload the frozen interpreter cannot import.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement

from pyscriptc import deps
from pyscriptc.bundleartifacts import Artifact, ArtifactManifest, load_wheel
from pyscriptc.bundletarget import BundleTarget
from pyscriptc.depsource import normalize_name
from pyscriptc.errors import SpikeError
from pyscriptc.tacc import tset

# boxed:begin
STAGING_CODE = "PS3107"

#: The staged record written at the bundle root: the manifest that was
#: staged plus the payload accounting, in one document.
MANIFEST_NAME = "dependency-manifest.json"

#: `.data` scheme roots that install into site-packages. Every other
#: scheme names a target the island layout has no answer for, so it is
#: refused rather than guessed (wheel binary format spec: schemes such as
#: `headers`, `scripts`, `data` and `platlib`-external roots are
#: installer-owned).
SITE_SCHEMES = ("purelib", "platlib")


class BundleStagingError(SpikeError):
    """A wheel could not be laid out into the bundle's site-packages."""

    def __init__(self, message: str) -> None:
        super().__init__(STAGING_CODE, message)


def _scheme_parts(artifact: Artifact, info: zipfile.ZipInfo) -> list[str]:
    """Member path as it lands relative to `site-packages`.

    Files directly under the wheel root map onto `site-packages`; a
    member under `<dist>-<ver>.data/<scheme>/` maps onto it only for
    `purelib`/`platlib`, matching the scheme elision
    `deps.materialise` applies. Any other scheme is a refusal, never a
    guess.
    """
    parts = deps._posix_parts(info.filename)
    if not parts:
        return []
    if parts[0].endswith(".data"):
        if len(parts) < 2:
            raise BundleStagingError(
                f"{artifact.filename}: member {info.filename!r} names a `.data` root with no scheme"
            )
        scheme = parts[1]
        if scheme not in SITE_SCHEMES:
            raise BundleStagingError(
                f"{artifact.filename}: `.data` scheme {scheme!r} is not staged "
                f"(only {', '.join(SITE_SCHEMES)} land in site-packages)"
            )
        parts = parts[2:]
    return parts


def _check_wheel(artifact: Artifact, data: bytes, target: BundleTarget) -> None:
    """Every refusal a wheel can raise, decided before staging writes.

    Tag compatibility is checked against the whole tag set the target
    accepts (the same list `bundleartifacts.select_wheels` filters on),
    so a wheel that matched the manifest cannot be refused here unless
    the manifest was built for another target.
    """
    supported = {str(tag) for tag in target.wheel_tags()}
    if artifact.tag not in supported:
        raise BundleStagingError(
            f"{artifact.filename}: tag {artifact.tag} does not match "
            f"{target.describe()} ({len(supported)} accepted tags)"
        )
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            # `_safe_member` enforces the traversal and symlink rules the
            # deps stager holds; re-checking here keeps a compromised or
            # hand-built manifest from writing outside the bundle.
            deps._safe_member(info)
            if not info.is_dir():
                _scheme_parts(artifact, info)


def _extract_wheel(artifact: Artifact, data: bytes, dest: Path) -> int:
    """Extract one verified wheel into `dest`; returns the file count."""
    count = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            parts = _scheme_parts(artifact, info)
            if not parts:
                continue
            target = deps._join_parts(dest, parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))
            count += 1
    return count


def stage_artifacts(
    manifest: ArtifactManifest,
    cache: Path | None,
    lib_dir: Path,
    version: str,
) -> Path:
    """Install the manifest's wheels into `lib/python<version>/site-packages`.

    Verification happens before staging: every wheel's bytes are
    re-hashed on load (`load_wheel`) and every member passes
    `_check_wheel`, so a refusal leaves no half-installed site tree. The
    staged tree itself lands in one `os.replace`, mirroring the
    bundle-level atomic move `stage_bundle` performs.
    """
    site_packages = lib_dir / f"python{version}" / "site-packages"
    wheels: list[tuple[Artifact, bytes]] = []
    blob_cache = cache if cache is not None else deps.cache_root()
    for artifact in manifest.artifacts:
        data = load_wheel(artifact, blob_cache)
        _check_wheel(artifact, data, manifest.target)
        wheels.append((artifact, data))
    if not wheels:
        site_packages.mkdir(parents=True, exist_ok=True)
        return site_packages
    site_packages.parent.mkdir(parents=True, exist_ok=True)
    tmp = deps._make_temp_dir(site_packages.parent)
    try:
        for artifact, data in wheels:
            _extract_wheel(artifact, data, tmp)
        if site_packages.exists():
            deps._rmtree_quietly(site_packages)
        tmp.rename(site_packages)
    finally:
        if tmp.exists():
            deps._rmtree_quietly(tmp)
    return site_packages


def _tree_size(root: Path) -> tuple[int, int]:
    """Total file bytes and file count under `root`, following no links."""
    total_bytes = 0
    total_files = 0
    if not root.exists():
        return total_bytes, total_files
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            total_bytes += path.stat().st_size
            total_files += 1
    return total_bytes, total_files


def write_manifest(
    staging: Path,
    manifest: ArtifactManifest,
    site_packages: Path,
) -> Path:
    """Record what was staged, plus the payload split, at the bundle root.

    The document is the artifact manifest itself (schema
    `pyscriptc.bundle-artifacts`, version 1) with one added optional key,
    `sizes`, which carries the dependency payload (the staged
    `site-packages` tree) separately from the runtime payload (the rest
    of the bundle) so the size report can attribute each byte. Readers
    that do not know `sizes` ignore it.
    """
    dep_bytes, dep_files = _tree_size(site_packages)
    bundle_bytes, bundle_files = _tree_size(staging)
    document: dict[str, Any] = manifest.to_dict()
    tset(
        document,
        "sizes",
        {
            "dependencyBytes": dep_bytes,
            "dependencyFiles": dep_files,
            "runtimeBytes": bundle_bytes - dep_bytes,
            "runtimeFiles": bundle_files - dep_files,
        },
    )
    target = staging / MANIFEST_NAME
    target.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return target


def provided_names(manifest: ArtifactManifest) -> set[str]:
    """Lowercased module roots the staged wheels provide.

    Covers both spellings an unannotated import can hit: the wheel's
    declared import names and the distribution's own module spelling
    (`some-pkg` → `some_pkg`). `_main` warns for a scanned dependency
    root missing from this set.
    """
    names: set[str] = set()
    for artifact in manifest.artifacts:
        names.add(artifact.distribution.replace("-", "_"))
        for name in artifact.import_names:
            names.add(name.lower())
    return names


def _requires(data: bytes) -> list[str]:
    """The `Requires-Dist` values of a wheel's METADATA (the header block only)."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.endswith(".dist-info/METADATA"):
                text = archive.read(name).decode("utf-8")
                break
        else:
            return []
    requires: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            break
        if line.startswith("Requires-Dist:"):
            requires.append(line.split(":", 1)[1].strip())
    return requires


def select_artifacts(
    manifest: ArtifactManifest,
    roots: Sequence[str],
    cache: Path | None,
) -> ArtifactManifest:
    """The transitive closure of wheels the program's import roots need.

    A lock resolves the whole declared set — a dev checkout's tools included —
    so the bundle stages the closure: the wheels providing a scanned root,
    then each staged wheel's `Requires-Dist` followed through the manifest,
    with the requirement's marker answered for the bundle target (extras are
    not requested, so an optional edge never widens the payload). Roots match
    a wheel by its verified `import_names` as well as its distribution
    spelling, so `yaml` stages `PyYAML` and `PIL` stages `Pillow`. Wheels are
    read through `load_wheel`, so the closure walk re-verifies every blob it
    touches.
    """
    wanted = {root.strip().lower().replace("-", "_") for root in roots}
    wanted.discard("")
    if not wanted:
        return ArtifactManifest(target=manifest.target, lock_sha256=manifest.lock_sha256, artifacts=())
    by_distribution = {artifact.distribution: artifact for artifact in manifest.artifacts}
    environment = {**manifest.target.marker_environment(), "extra": ""}
    blob_cache = cache if cache is not None else deps.cache_root()
    chosen: dict[str, Artifact] = {}
    queue = [
        artifact
        for artifact in manifest.artifacts
        if ({artifact.distribution.replace("-", "_")} | {n.lower() for n in artifact.import_names}) & wanted
    ]
    while queue:
        artifact = queue.pop()
        if artifact.distribution in chosen:
            continue
        chosen[artifact.distribution] = artifact
        for spec in _requires(load_wheel(artifact, blob_cache)):
            try:
                requirement = Requirement(spec)
            except InvalidRequirement:
                continue
            marker = requirement.marker
            if marker is not None:
                try:
                    if not marker.evaluate(environment):
                        continue
                except Exception:
                    continue
            needed = by_distribution.get(normalize_name(requirement.name))
            if needed is not None and needed.distribution not in chosen:
                queue.append(needed)
    return ArtifactManifest(
        target=manifest.target,
        lock_sha256=manifest.lock_sha256,
        artifacts=tuple(artifact for artifact in manifest.artifacts if artifact.distribution in chosen),
    )


def exclude_artifacts(
    manifest: ArtifactManifest,
    excluded_roots: Sequence[str],
) -> ArtifactManifest:
    """Drop wheels a `--bundle-exclude` root names, keeping the rest.

    A root matches a wheel when it equals an import name the wheel
    provides or the distribution's module spelling, so
    `--bundle-exclude pkg` stays explicit about which host-provided or
    dead import it covers.
    """
    dropped = {root.strip().lower().replace("-", "_") for root in excluded_roots}
    dropped.discard("")
    if not dropped:
        return manifest
    kept = [
        artifact
        for artifact in manifest.artifacts
        if not ({artifact.distribution.replace("-", "_")} | {n.lower() for n in artifact.import_names}) & dropped
    ]
    if len(kept) == len(manifest.artifacts):
        return manifest
    return ArtifactManifest(
        target=manifest.target,
        lock_sha256=manifest.lock_sha256,
        artifacts=tuple(kept),
    )


# boxed:end
