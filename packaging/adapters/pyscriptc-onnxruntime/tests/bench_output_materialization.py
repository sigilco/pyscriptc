# SPDX-License-Identifier: Apache-2.0
"""Veneer throughput/memory benchmark for ONNX output materialization.

The shim is replaced by a fixed in-memory frame: the measurement isolates
the Python conversion layer issue #2322 targets, without depending on an
ONNX Runtime download. Run from the repository checkout:

    python3 packaging/adapters/pyscriptc-onnxruntime/tests/bench_output_materialization.py
"""

from __future__ import annotations

import os
import struct
import sys
import time
import tracemalloc

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import onnxio  # noqa: E402 - the repo-local src path is inserted above

ELEMS = 512 * 512
PAYLOAD = b"\0" * (ELEMS * 4)


def _name(frame: bytes, text: str) -> bytes:
    data = text.encode("utf-8")
    return frame + struct.pack("<I", len(data)) + data


def _shape(frame: bytes, dtype: int, dims: list[int]) -> bytes:
    frame += struct.pack("<II", dtype, len(dims))
    for dim in dims:
        frame += struct.pack("<q", dim)
    return frame


def _frames() -> tuple[bytes, bytes]:
    io = b"T" + struct.pack("<II", 0, 1)
    io = _name(io, "y")
    io = _shape(io, onnxio.DTYPE_FLOAT32, [ELEMS])
    out = b"T" + struct.pack("<I", 1)
    out = _name(out, "y")
    out = _shape(out, onnxio.DTYPE_FLOAT32, [ELEMS])
    out += struct.pack("<Q", len(PAYLOAD)) + PAYLOAD
    return io, out


def _session() -> onnxio.InferenceSession:
    io, out = _frames()
    onnxio.onnxio_low.open_session = lambda _model: b"T" + (1).to_bytes(8, "little", signed=True)
    onnxio.onnxio_low.io_names = lambda _handle: io
    onnxio.onnxio_low.run = lambda _handle, _desc, _data: out
    return onnxio.InferenceSession(b"model")


def _throughput(fn, rounds: int) -> float:
    start = time.perf_counter()
    for _ in range(rounds):
        rows = fn([])
        if len(rows[0].raw) != len(PAYLOAD):
            raise ValueError("bad benchmark frame")
    elapsed = time.perf_counter() - start
    return ELEMS * rounds / elapsed / 1_000_000


def _peak_alloc(fn, rounds: int) -> float:
    tracemalloc.start()
    tracemalloc.clear_traces()
    for _ in range(rounds):
        rows = fn([])
        if len(rows[0].raw) != len(PAYLOAD):
            raise ValueError("bad benchmark frame")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return peak / (1024 * 1024)


def main() -> None:
    sess = _session()
    for label, fn, rounds in (("run", sess.run, 5), ("run_raw", sess.run_raw, 200)):
        throughput = _throughput(fn, rounds)
        peak = _peak_alloc(fn, 2)
        print(f"{label}: {throughput:.1f}M values/s, traced peak {peak:.1f} MiB")


if __name__ == "__main__":
    main()
