# SPDX-License-Identifier: Apache-2.0
"""Download and compress the pinned browser clang/lld toolchain assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

from zstd_compress import compress_zstd

RELEASE = "https://github.com/cppstudio-io/wasm-clang-runtime/releases/download/v0.1.0"
MEMFS = "https://raw.githubusercontent.com/binji/wasm-clang/master/memfs"
ASSETS = {
    "clang22": "3f3da7691ecc5d02d7f056ba849eed408fcf494656ad65b5756ba285e59d30a5",
    "lld22": "4d88d4faa2bbe22dfb099bf28d8c5884fb3e90462acca4057dbb96746ce99ac4",
    "sysroot22.tar": "d991c621cdf9b4640c2cd4aa21abb08491c2ae6ef9917cac5c6065553604bcec",
    "memfs": "2c72ee42bd9430029dda8c6bafc9f37143f6fe88d5f1ea950a70259ab748bcfe",
}


def download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as response:
        return response.read()


def fetch(output: Path) -> dict[str, object]:
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, expected in ASSETS.items():
        url = MEMFS if name == "memfs" else f"{RELEASE}/{name}"
        raw = download(url)
        digest = hashlib.sha256(raw).hexdigest()
        if digest != expected:
            raise RuntimeError(f"{name} sha256 mismatch: got {digest}")
        (output / name).write_bytes(raw)
        if name == "sysroot22.tar":
            continue
        zstname = f"{name}.zst"
        (output / zstname).write_bytes(compress_zstd(raw))
        rows.append({"file": zstname, "sha256": digest, "bytes": len(raw)})
    return {"assets": rows, "sysroot": str(output / "sysroot22.tar")}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(fetch(args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
