# SPDX-License-Identifier: Apache-2.0
"""Locked wheel artifacts as an application-receipt dependency provider.

This is the receipt-side twin of the bundle staging path: the same PEP 751
lock, target selection, sha256 verification and exact wheel extraction stage
the site the oracle imports from. Nothing installs or runs a build backend.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any

from benchmarks.app_receipts.dependencies import DependencyError, PreparedDependencies
from benchmarks.app_receipts.harness import MeasureContext
from benchmarks.app_receipts.manifest import Scenario
from benchmarks.app_receipts.measure import Artifact, measured
from pyscriptc import bundleartifacts, bundlestaging, bundletarget, deps, embed

LICENSE_NAMES = ("license", "licence", "notice", "copying")


class LockedArtifactProvider:
    """Stage the scenario's locked target wheels for the oracle and compile."""

    def prepare(self, scenario: Scenario, workdir: Path) -> PreparedDependencies:
        if scenario.lock is None:
            raise DependencyError("locked artifact staging needs the scenario to declare a lock")
        if not scenario.lock.name.startswith("pylock"):
            raise DependencyError(f"{scenario.lock.name} is not a PEP 751 pylock artifact")
        target = bundletarget.target_from_lock(embed.read_lock(), embed.host_platform())
        cache = deps.cache_root()
        lock_text = scenario.lock.read_text(encoding="utf-8")
        # PYSC_NETWORK_TESTS=1 is the receipt network opt-in. Without it the
        # sha256 blob cache is the only artifact source, exactly as in the
        # dependency tests.
        offline = os.environ.get("PYSC_NETWORK_TESTS") != "1"
        try:
            manifest = bundleartifacts.resolve_manifest(lock_text, target, cache, offline=offline)
            site = bundlestaging.stage_artifacts(
                manifest, cache, workdir / "locked-artifacts" / "lib", embed.python_version()
            )
        except Exception as error:
            raise DependencyError(str(error)) from error
        return PreparedDependencies(
            provider="locked-wheel-artifacts",
            site_dirs=(site,),
            distributions=tuple((artifact.distribution, artifact.version) for artifact in manifest.artifacts),
        )


def _bundle_root(artifact: Artifact) -> Path | None:
    for root in (artifact.root, artifact.output):
        if root.is_dir() and (root / bundlestaging.MANIFEST_NAME).is_file():
            return root
    return None


def _manifest(artifact: Artifact) -> tuple[Path, dict[str, Any]] | None:
    root = _bundle_root(artifact)
    if root is None:
        return None
    try:
        return root, json.loads((root / bundlestaging.MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def dependency_manifest_payload(artifact: Artifact) -> dict[str, Any] | None:
    """Read the bundle's dependency manifest as the core payload measurement."""

    found = _manifest(artifact)
    if found is None:
        return None
    _root, document = found
    sizes = document.get("sizes", {})
    return measured(
        source="dependency-manifest",
        bytes=sizes.get("dependencyBytes", 0),
        files=sizes.get("dependencyFiles", 0),
        distributions=[
            {"name": row["distribution"], "version": row["version"]} for row in document.get("artifacts", [])
        ],
    )


def _record_paths(info: Path) -> list[str]:
    record = info / "RECORD"
    if not record.is_file():
        return []
    try:
        with record.open(encoding="utf-8", newline="") as handle:
            return [row[0] for row in csv.reader(handle) if row]
    except (OSError, UnicodeDecodeError, csv.Error):
        return []


def _licensed(path: str) -> bool:
    parts = path.lower().split("/")
    return any(part.startswith(LICENSE_NAMES) for part in parts[-2:])


def _distribution_payload(site: Path, info: Path) -> tuple[int, int, int, int]:
    payload_bytes = payload_files = license_bytes = license_files = 0
    for name in _record_paths(info):
        path = site / name
        if not path.is_file() or path.is_symlink():
            continue
        size = path.stat().st_size
        payload_bytes += size
        payload_files += 1
        if _licensed(name):
            license_bytes += size
            license_files += 1
    return payload_bytes, payload_files, license_bytes, license_files


class DependencyArtifacts:
    """The receipt evidence that locked wheel artifacts staged the payload."""

    name = "dependencyArtifacts"

    def measure(self, context: MeasureContext) -> dict[str, Any]:
        found = _manifest(context.artifact)
        if found is None:
            return {"status": "unavailable", "reason": "the artifact carries no dependency manifest"}
        root, document = found
        sites = sorted(path for path in root.glob("lib/python*/site-packages") if path.is_dir())
        rows: list[dict[str, Any]] = []
        for artifact in document.get("artifacts", []):
            dist_info = f"{artifact['distribution'].replace('-', '_')}-{artifact['version']}.dist-info"
            info = next((site / dist_info for site in sites if (site / dist_info).is_dir()), None)
            # Wheel dist-info directory spellings normalize `-` to `_` but may
            # preserve case; fall back to the METADATA name/version pair.
            if info is None:
                candidates = [path for site in sites for path in site.glob("*.dist-info")]
                info = next((path for path in candidates if path.name.lower() == dist_info.lower()), None)
            payload_bytes = payload_files = license_bytes = license_files = 0
            if info is not None:
                payload_bytes, payload_files, license_bytes, license_files = _distribution_payload(info.parent, info)
            rows.append(
                {
                    "distribution": artifact["distribution"],
                    "version": artifact["version"],
                    "filename": artifact["filename"],
                    "sha256": artifact["sha256"],
                    "tag": artifact["tag"],
                    "wheelBytes": artifact["size"],
                    "uncompressedBytes": artifact["uncompressedSize"],
                    "importNames": artifact.get("importNames", []),
                    "pure": artifact.get("pure", False),
                    "payloadBytes": payload_bytes,
                    "payloadFiles": payload_files,
                    "licenseBytes": license_bytes,
                    "licenseFiles": license_files,
                    "licenseTree": license_files > 0,
                }
            )
        return measured(
            source=bundlestaging.MANIFEST_NAME,
            lockSha256=document.get("lockSha256", ""),
            artifacts=rows,
        )
