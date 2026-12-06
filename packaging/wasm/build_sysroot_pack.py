# SPDX-License-Identifier: Apache-2.0
"""Build the reduced WASI linker sysroot used by the browser compiler."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

KEEP = {
    "lib/wasm32-wasip1/crt1.o",
    "lib/wasm32-wasip1/libc.a",
    "lib/wasm32-wasip1/libm.a",
    "lib/wasm32-wasip1/libclang_rt.builtins.a",
}


def build(source: Path, output: Path) -> dict[str, object]:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(source) as tin, output.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=9, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tout:
                for directory in ("lib", "lib/wasm32-wasip1"):
                    info = tarfile.TarInfo(directory)
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    tout.addfile(info)
                for member in tin.getmembers():
                    if member.name not in KEEP:
                        continue
                    data = tin.extractfile(member).read() if member.isfile() else b""
                    info = tarfile.TarInfo(member.name)
                    info.size = len(data)
                    info.mode = 0o644
                    tout.addfile(info, io.BytesIO(data))
    return {
        "path": str(output),
        "size": output.stat().st_size,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
