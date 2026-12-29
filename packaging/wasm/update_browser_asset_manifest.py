# SPDX-License-Identifier: Apache-2.0
"""Regenerate the pinned browser compiler asset manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

ASSET_FILES = [
    "ir2obj22.zst",
    "lld22.zst",
    "memfs.zst",
    "pyscriptc-runtime-wasm32-wasi.tar.zst",
    "pyscriptc-web.tar.zst",
    "sysroot22.tar.zst",
]
HARD_BUDGET = 35 * 1024 * 1024
TARGET_BUDGET = 25 * 1024 * 1024


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def decompress_zstd(data: bytes) -> bytes:
    try:
        from compression.zstd import decompress
    except ImportError:
        proc = subprocess.run(["zstd", "-d", "-q", "-c"], input=data, capture_output=True)
        if proc.returncode:
            raise RuntimeError("zstd decompression requires Python 3.14 or the zstd executable") from None
        return proc.stdout
    return decompress(data)


def build(root: Path) -> dict[str, object]:
    rows = []
    for filename in ASSET_FILES:
        compressed = (root / filename).read_bytes()
        raw = decompress_zstd(compressed)
        rows.append(
            {
                "file": filename,
                "compressedBytes": len(compressed),
                "bytes": len(raw),
                "sha256": sha256(raw),
                "compressedSha256": sha256(compressed),
            }
        )
    return {
        "schema": 1,
        "generatedBy": "packaging/wasm",
        "assets": rows,
        "budgets": {
            "firstActivationCompressedBytesHard": HARD_BUDGET,
            "firstActivationCompressedBytesTarget": TARGET_BUDGET,
        },
    }


def update_frontend_payload_pin(root: Path) -> Path:
    row = next(item for item in build(root)["assets"] if item["file"] == "pyscriptc-web.tar.zst")
    worker = root.parent / "compiler-workers" / "frontend-worker.js"
    text = worker.read_text(encoding="utf-8")
    text, sha_count = re.subn(
        r"const PAYLOAD_SHA256 = '[0-9a-f]{64}';",
        f"const PAYLOAD_SHA256 = '{row['compressedSha256']}';",
        text,
    )
    text, size_count = re.subn(
        r"const PAYLOAD_BYTES = \d+;",
        f"const PAYLOAD_BYTES = {row['compressedBytes']};",
        text,
    )
    if sha_count != 1 or size_count != 1:
        raise RuntimeError(f"{worker} does not carry exactly one compiler payload pin")
    worker.write_text(text, encoding="utf-8")
    return worker


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    manifest = build(args.root)
    target = args.root / "manifest.json"
    target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    worker = update_frontend_payload_pin(args.root)
    print(target)
    print(worker)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
