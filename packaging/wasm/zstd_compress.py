# SPDX-License-Identifier: Apache-2.0
"""Deterministic zstd compression for pinned browser compiler assets."""

from __future__ import annotations

import subprocess


def compress_zstd(data: bytes, level: int = 19) -> bytes:
    try:
        from zstandard import ZstdCompressor
    except ImportError:
        proc = subprocess.run(["zstd", f"-{level}", "-q", "-c"], input=data, capture_output=True)
        if proc.returncode:
            raise RuntimeError("zstd compression requires the zstandard package or zstd executable") from None
        return proc.stdout
    return ZstdCompressor(
        level=level,
        write_content_size=True,
        write_checksum=False,
        write_dict_id=False,
    ).compress(data)
