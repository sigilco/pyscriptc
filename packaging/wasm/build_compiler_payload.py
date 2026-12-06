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
EXCLUDE_DIRS = {"__pycache__", "_typeshed", "_pyright_stubs"}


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
            if rel.startswith("runtime/"):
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
