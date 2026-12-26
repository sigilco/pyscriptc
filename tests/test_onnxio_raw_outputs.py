"""Raw output tensors: the streaming hot path avoids elementwise unpacking."""

from __future__ import annotations

import shutil
import struct
from pathlib import Path

import pytest
from tests.test_gates import run_cli

import onnxio


def _name(frame: bytes, text: str) -> bytes:
    data = text.encode("utf-8")
    return frame + struct.pack("<I", len(data)) + data


def _shape(frame: bytes, dtype: int, shape: list[int]) -> bytes:
    frame += struct.pack("<II", dtype, len(shape))
    for dim in shape:
        frame += struct.pack("<q", dim)
    return frame


def _io_names_frame() -> bytes:
    frame = b"T" + struct.pack("<II", 1, 1)
    frame = _name(frame, "x")
    frame = _shape(frame, onnxio.DTYPE_FLOAT32, [3])
    frame = _name(frame, "y")
    frame = _shape(frame, onnxio.DTYPE_FLOAT32, [3])
    return frame


def _run_frame(payload: bytes, *, bytecount: int | None = None) -> bytes:
    frame = b"T" + struct.pack("<I", 1)
    frame = _name(frame, "y")
    frame = _shape(frame, onnxio.DTYPE_FLOAT32, [3])
    frame += struct.pack("<Q", len(payload) if bytecount is None else bytecount)
    return frame + payload


def _session(
    monkeypatch: pytest.MonkeyPatch, payload: bytes, *, bytecount: int | None = None
) -> onnxio.InferenceSession:
    monkeypatch.setattr(onnxio.onnxio_low, "open_session", lambda _model: b"T" + (1).to_bytes(8, "little", signed=True))
    monkeypatch.setattr(onnxio.onnxio_low, "io_names", lambda _handle: _io_names_frame())
    monkeypatch.setattr(
        onnxio.onnxio_low,
        "run",
        lambda _handle, _desc, _data: _run_frame(payload, bytecount=bytecount),
    )
    return onnxio.InferenceSession(b"model")


def test_run_raw_carries_the_output_bytes_without_value_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = struct.pack("<fff", 3.0, -6.0, 14.0)
    sess = _session(monkeypatch, payload)

    out = sess.run_raw([onnxio.input_f32("x", [1.5, -3.0, 7.0], [3])])

    assert len(out) == 1
    assert out[0].name == "y"
    assert out[0].shape == [3]
    assert out[0].dtype == onnxio.DTYPE_FLOAT32
    assert out[0].raw == payload
    assert out[0].f32_values == []
    assert out[0].i64_values == []


def test_run_keeps_the_compatibility_lists_and_carries_raw(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = struct.pack("<fff", 3.0, -6.0, 14.0)
    sess = _session(monkeypatch, payload)

    out = sess.run([onnxio.input_f32("x", [1.5, -3.0, 7.0], [3])])

    assert out[0].raw == payload
    assert out[0].f32_values == [3.0, -6.0, 14.0]


def test_output_bytecount_mismatch_is_a_frame_error(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = struct.pack("<fff", 3.0, -6.0, 14.0)
    sess = _session(monkeypatch, payload, bytecount=len(payload) + 4)

    with pytest.raises(ValueError, match="output byte count != shape"):
        sess.run_raw([onnxio.input_f32("x", [1.5, -3.0, 7.0], [3])])


def test_run_raw_compiles_through_the_native_frontend(tmp_path: Path) -> None:
    """The added veneer stays inside the compilable Python subset."""
    repo = Path(__file__).resolve().parents[1]
    prog = tmp_path / "prog"
    shutil.copytree(repo / "src" / "onnxio", prog / "onnxio")
    (prog / "__main__.py").write_text(
        """import onnxio


def main() -> int:
    sess = onnxio.InferenceSession(b"model")
    raw = sess.run_raw([])
    unpacked = sess.run([])
    print(len(raw) + len(unpacked))
    return 0


raise SystemExit(main())
""",
        encoding="utf-8",
    )

    got = run_cli(
        "compile",
        str(prog),
        "--skip-check",
        "--emit",
        "llvm",
        "--ffi",
        str(repo / "packaging" / "adapters" / "pyscriptc-onnxruntime" / "ffi.toml"),
        "-o",
        str(tmp_path / "out.ll"),
    )

    assert got.returncode == 0, got.stderr
    assert (tmp_path / "out.ll").is_file()
