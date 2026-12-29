# SPDX-License-Identifier: Apache-2.0
"""Assemble the versioned browser-compiler release bundle.

The bundle is the consumption unit for embedders and pinned playground
deploys: the hash-pinned compiler assets (ir2obj, wasm-ld, sysroot, memfs, the
runtime pack and the pyscriptc payload), the worker drivers, the wasi
shim and the pyodide runtime the sync step copies out of the pinned npm
dependencies, plus a manifest naming the version and every file's
sha256. Everything rides in one zstd-compressed tar so a consumer pins
one file and one hash.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import tarfile
from pathlib import Path

from zstd_compress import compress_zstd

TREES = ("compiler-assets", "compiler-workers", "wasi-shim")


def build(public: Path, version: str, output: Path) -> dict[str, object]:
    entries: dict[str, bytes] = {}
    rows = []
    for tree in TREES:
        root = public / tree
        if not root.is_dir():
            raise SystemExit(f"{root} is missing; run the sync step first")
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            data = path.read_bytes()
            arcname = f"pyscriptc-wasm-{version}/{tree}/{path.relative_to(root)}"
            entries[arcname] = data
            rows.append(
                {
                    "file": str(arcname).split("/", 1)[1],
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
    manifest = {
        "schema": 1,
        "version": version,
        "assets": rows,
    }
    entries[f"pyscriptc-wasm-{version}/bundle-manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode()

    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as tf:
        for arcname in sorted(entries):
            data = entries[arcname]
            info = tarfile.TarInfo(arcname)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))
    compressed = compress_zstd(tar.getvalue())
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"pyscriptc-wasm-{version}.tar.zst"
    target.write_bytes(compressed)
    return {
        "file": target.name,
        "compressedBytes": len(compressed),
        "sha256": hashlib.sha256(compressed).hexdigest(),
        "files": len(rows),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("public", type=Path, help="apps/web/public with the sync step run")
    parser.add_argument("version", help="version string without the leading v")
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.public, args.version, args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
