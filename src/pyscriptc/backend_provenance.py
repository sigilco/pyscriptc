# SPDX-License-Identifier: Apache-2.0
"""Artifact provenance for backend capability bindings."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from pyscriptc.ffi_manifest import FfiManifest


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_inputs(manifest: FfiManifest) -> list[dict[str, str]]:
    inputs: list[dict[str, str]] = []
    base = manifest.path.parent
    for source in manifest.sources:
        names = [source.path] if source.path else list(source.objects)
        for name in names:
            resolved = base / name
            inputs.append(
                {
                    "path": name,
                    "sha256": _sha256(resolved),
                    "kind": "source" if source.path else "object",
                }
            )
        for dependency in source.depends:
            inputs.append(
                {
                    "path": dependency,
                    "sha256": _sha256(base / dependency),
                    "kind": "dependency",
                }
            )
    return inputs


def backend_provenance(manifests: list[FfiManifest]) -> list[dict[str, Any]]:
    """The deterministic backend audit rows carried by a compile report."""
    rows: list[dict[str, Any]] = []
    backend_manifests = [manifest for manifest in manifests if manifest.backend is not None]
    for manifest in sorted(backend_manifests, key=lambda item: item.backend.capability if item.backend else ""):
        backend = manifest.backend
        if backend is None:
            continue
        rows.append(
            {
                "name": backend.name,
                "capability": backend.capability,
                "version": backend.version,
                "backendAbi": backend.abi,
                "module": manifest.module,
                "manifest": manifest.path.name,
                "manifestSha256": _sha256(manifest.path),
                "inputs": _source_inputs(manifest),
                "libs": list(manifest.libs),
                "libDirs": list(manifest.lib_dirs),
                "includeDirs": list(manifest.include_dirs),
            }
        )
    return rows
