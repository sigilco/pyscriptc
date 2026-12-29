# SPDX-License-Identifier: Apache-2.0
"""Build the compressed pyscriptc Python payload used by the browser compiler."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import tarfile
from pathlib import Path

from zstd_compress import compress_zstd

INCLUDE_SUFFIXES = {".py", ".json", ".c", ".h", ".toml"}
# `parser` is the native-parser lane (#2366): the future kernel frontend,
# but slice 1 ships no kernel consumer of it, so the payload does not carry
# it yet. It joins the inventory when the browser compile path imports it.
EXCLUDE_DIRS = {"__pycache__", "_typeshed", "_pyright_stubs", "cli", "parser"}

# Host-only planes are not part of the browser compiler kernel: CLI/project
# discovery, package dependency solving, checker subprocess adapters, host
# runtime caches/toolchain shims, packaging, delegates, and the experimental
# MIR lane. The browser API compiles one already-typed module with no bridge,
# dependency roots, host checker, island fallback, or host linker. Keep this
# list aligned with `test_browser_kernel_excludes_host_toolchain_plane` and
# the browser compile feature matrix.
HOST_ONLY_FILES = {
    "__main__.py",
    "assess.py",
    "backend_provenance.py",
    "bindeps.py",
    "binding.py",
    "extmod.py",
    "boundary.py",
    "bundle.py",
    "bundleartifacts.py",
    "bundlestaging.py",
    "bundletarget.py",
    "cachetemp.py",
    "check.py",
    "config.py",
    "contractinfer.py",
    "coverage.py",
    "debug.py",
    "delegate.py",
    "depircache.py",
    "deps.py",
    "drivercache.py",
    "depsource.py",
    "diagnostics.py",
    "doctor.py",
    "embed.py",
    "emit/_mir_in.py",
    "emit/llvm/_driver.py",
    "emitlib.py",
    "emitter.py",
    "engine_gate.py",
    "engine_manifest.py",
    "factsbridge.py",
    "ffi_manifest.py",
    "dwarf.py",
    "imports.py",
    "infercache.py",
    "infercoverage.py",
    "inferfacts.py",
    "infergate.py",
    "inferrunner.py",
    "irverify.py",
    "island_engine.py",
    "island-boundary.json",
    "licenses.py",
    "llvm.py",
    "llvverify.py",
    "log.py",
    "mir.py",
    "miremit.py",
    "mirlower.py",
    "mirprint.py",
    "mirverify.py",
    "mobile.py",
    "onefile.py",
    "owninfer.py",
    "package.py",
    "pipeline.py",
    "project.py",
    "reduce.py",
    "rtcache.py",
    "runcache.py",
    "selfpack.py",
    "sigregistry.py",
    "sitedeps.py",
    "stdlibzip.py",
    "stubs.py",
    "telemetry.py",
    "tirhash.py",
    "typefacts.py",
    "verify.py",
    "wasm_adapter.py",
    "zigshim.py",
}


def build(repo: Path, output: Path) -> dict[str, object]:
    root = repo / "src" / "pyscriptc"
    entries: list[tuple[str, bytes]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if path.suffix not in INCLUDE_SUFFIXES:
                continue
            rel = path.relative_to(root).as_posix()
            # Runtime C/H sources are host compiler inputs; the browser links the
            # prebuilt runtime object pack instead.
            if rel.startswith("runtime/") or rel in HOST_ONLY_FILES:
                continue
            entries.append((f"pyscriptc/{rel}", path.read_bytes()))
    output.parent.mkdir(parents=True, exist_ok=True)
    uncompressed = io.BytesIO()
    with tarfile.open(fileobj=uncompressed, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    output.write_bytes(compress_zstd(uncompressed.getvalue()))
    return {
        "path": str(output),
        "size": output.stat().st_size,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "entries": len(entries),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.repo, args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
