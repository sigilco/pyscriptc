# SPDX-License-Identifier: Apache-2.0
"""Build the pinned wasm32 WASI runtime object pack for the browser compiler."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

from zstd_compress import compress_zstd

from pyscriptc.emit.llvm._driver import WASM_RUNTIME_EXCLUDED_SOURCES
from pyscriptc.target import TARGET_CPYTHON

WASM_FLAGS = [
    "-O2",
    "-mllvm",
    "-wasm-enable-sjlj",
    "-mllvm",
    "-wasm-use-legacy-eh=false",
    "-D__wasm_exception_handling__",
    "-Xclang",
    "-target-feature",
    "-Xclang",
    "+exception-handling",
    "-target",
    "wasm32-wasi-musl",
]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _compile_one(zig: str, source: Path, output: Path) -> tuple[str, str]:
    argv = [zig, "cc", *WASM_FLAGS, "-c", str(source), "-o", str(output)]
    proc = subprocess.run(argv, capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(f"{source.name} failed: {proc.stderr[-1000:]}")
    return source.name, _sha256(output.read_bytes())


def _compile_zig_one(zig: str, source: Path, output: Path) -> tuple[str, str]:
    # The ported units (ps_*.zig): no C compiler parses zig source, so they
    # build through `zig build-obj` exactly like the compiler driver's
    # per-unit loop - the preview1 core target every wasm lane shares (zig
    # does not know the wasip2/p3 triples), ReleaseSafe, libc linked.
    argv = [
        zig,
        "build-obj",
        "-O",
        "ReleaseSafe",
        "-lc",
        "-fno-stack-check",
        "-fstrip",
        "-target",
        "wasm32-wasi",
        str(source),
        f"-femit-bin={output}",
    ]
    proc = subprocess.run(argv, capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(f"{source.name} failed: {proc.stderr[-1000:]}")
    return source.name, _sha256(output.read_bytes())


def build(repo: Path, output: Path, zig: str) -> dict[str, object]:
    runtime = repo / "src" / "pyscriptc" / "runtime"
    sources = sorted(
        p for p in runtime.glob("*.c") if p.name not in WASM_RUNTIME_EXCLUDED_SOURCES and p.name != "ps_island.c"
    )
    sources.append(runtime / "wasm" / "rt_wasm.c")
    objects: list[tuple[str, bytes]] = []
    with tempfile.TemporaryDirectory(prefix="pysc-wasm-rt-") as td:
        tmp = Path(td)
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, os.cpu_count() or 2)) as pool:
            futures = []
            for source in sources:
                obj = tmp / f"{source.stem}.o"
                futures.append((obj, pool.submit(_compile_one, zig, source, obj)))
            for source in sorted(runtime.glob("ps_*.zig")):
                obj = tmp / f"{source.stem}.o"
                futures.append((obj, pool.submit(_compile_zig_one, zig, source, obj)))
            for obj, future in futures:
                name, digest = future.result()
                objects.append((f"rt/{obj.name}", obj.read_bytes()))
    manifest: dict[str, object] = {
        "schema": 1,
        "target": "wasm32-wasi-musl",
        "cpython": TARGET_CPYTHON,
        "flags": WASM_FLAGS,
        "objects": [{"path": path, "size": len(data), "sha256": _sha256(data)} for path, data in objects],
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    output.parent.mkdir(parents=True, exist_ok=True)
    uncompressed = io.BytesIO()
    with tarfile.open(fileobj=uncompressed, mode="w", format=tarfile.GNU_FORMAT) as tar:
        directory = tarfile.TarInfo("rt")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        tar.addfile(directory)
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest_bytes)
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(manifest_bytes))
        for path, data in objects:
            info = tarfile.TarInfo(path)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    output.write_bytes(compress_zstd(uncompressed.getvalue()))
    return {
        "path": str(output),
        "size": output.stat().st_size,
        "sha256": _sha256(output.read_bytes()),
        "objects": len(objects),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--zig", default="zig")
    args = parser.parse_args()
    print(json.dumps(build(args.repo, args.output, args.zig), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
