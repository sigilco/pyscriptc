"""onnxio: ONNX Runtime inference, compilable and CPython-debuggable.

The package shape every pyscriptc ecosystem package follows: the same
`import onnxio` runs on CPython (ctypes twin against the shared shim)
and lowers when compiling with
`--ffi packaging/adapters/pyscriptc-onnxruntime/ffi.toml`.

The MVP surface (issue #2102 layer 1): load a model from bytes, run it,
read the outputs. f32 and i64 tensors only, which covers the majority of
real models. The composer owns the frame packing and the Tensor shape;
the shim speaks raw bytes.

    sess = onnxio.InferenceSession(model_bytes)
    out = sess.run([onnxio.input_f32("x", [1.0, 2.0], [2])])
    print(out[0].f32_values)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

import onnxio_low

try:
    import pyscriptc_ndarray as _nd
except ImportError:
    # CPython never carries pyscriptc_ndarray - it is the compile-time
    # array shim - and never needs it: numpy arrays duck-type the same
    # surface. The future-annotations import above keeps the annotation
    # below from evaluating at runtime, so the unbound name is never
    # observed on this path.
    pass

DTYPE_FLOAT32 = 1
DTYPE_INT64 = 2
DTYPE_FLOAT64 = 3
DTYPE_INT32 = 4
DTYPE_BOOL = 5

_DTYPE_WIDTH = {1: 4, 2: 8, 3: 8, 4: 4, 5: 1}


@dataclass
class Tensor:
    """One input or output tensor. The dtype picks which value list the
    shim reads or fills: f32_values for DTYPE_FLOAT32, i64_values for
    DTYPE_INT64 - an int64 tensor keeps its exact bits, a float32 tensor
    its exact rounding, which a shared list could not promise."""

    name: str
    shape: list[int]
    dtype: int
    f32_values: list[float] = field(default_factory=list)
    i64_values: list[int] = field(default_factory=list)
    # The input_array fast path: the array's packed bytes straight from
    # tobytes(), skipping the elementwise python pack loop. Empty means
    # the value lists carry the input instead.
    raw: bytes = b""


def input_f32(name: str, values: list[float], shape: list[int]) -> Tensor:
    return Tensor(name=name, shape=shape, dtype=DTYPE_FLOAT32, f32_values=values)


def input_i64(name: str, values: list[int], shape: list[int]) -> Tensor:
    return Tensor(name=name, shape=shape, dtype=DTYPE_INT64, i64_values=values)


def input_f64(name: str, values: list[float], shape: list[int]) -> Tensor:
    return Tensor(name=name, shape=shape, dtype=DTYPE_FLOAT64, f32_values=values)


def input_i32(name: str, values: list[int], shape: list[int]) -> Tensor:
    return Tensor(name=name, shape=shape, dtype=DTYPE_INT32, i64_values=values)


def input_bool(name: str, values: list[int], shape: list[int]) -> Tensor:
    return Tensor(name=name, shape=shape, dtype=DTYPE_BOOL, i64_values=values)


def input_array(name: str, arr: _nd.ndarray, dtype: str) -> Tensor:
    """Feed an ndarray straight into the model - the duck-typed interop
    (issue #2102 layer 3): numpy arrays on CPython, pyscriptc_ndarray
    arrays compiled, both answering shape/dtype/tobytes over the same
    surface. The bytes ride tobytes() directly into the frame, skipping
    the elementwise pack loop; both array libraries pack contiguous
    little-endian in C order, which is exactly the frame layout.

    dtype is arr.dtype read at the caller's own site: inside any callee
    the compile-time dtype of a bare ndarray annotation erases to the
    default, so the precise spelling only exists where the array was
    created. On CPython pass arr.dtype as it is - the numpy dtype object
    stringifies to the same vocabulary here.

    Zero-copy is not promised in either world: the frame crossing copies
    regardless. True zero-copy needs a raw-buffer-address crossing (the
    #1209 DLPack seam) plus pinning guarantees - documented in the layer
    roadmap.
    """
    dt = str(dtype)
    code = 0
    if dt == "float32":
        code = DTYPE_FLOAT32
    elif dt == "int64":
        code = DTYPE_INT64
    elif dt == "float64":
        code = DTYPE_FLOAT64
    elif dt == "int32":
        code = DTYPE_INT32
    elif dt == "bool":
        code = DTYPE_BOOL
    if code == 0:
        raise ValueError("onnxio: unsupported array dtype " + dt)
    shape: list[int] = []
    for dim in arr.shape:
        shape.append(dim)
    return Tensor(name=name, shape=shape, dtype=code, raw=arr.tobytes())


def _read_u32(frame: bytes, pos: int) -> tuple[int, int]:
    return struct.unpack_from("<I", frame, pos)[0], pos + 4


def _read_i64(frame: bytes, pos: int) -> tuple[int, int]:
    return struct.unpack_from("<q", frame, pos)[0], pos + 8


def _read_u64(frame: bytes, pos: int) -> tuple[int, int]:
    return struct.unpack_from("<Q", frame, pos)[0], pos + 8


def _read_name(frame: bytes, pos: int) -> tuple[str, int]:
    nlen, pos = _read_u32(frame, pos)
    return frame[pos : pos + nlen].decode("utf-8"), pos + nlen


def _raise_error(prefix: str) -> None:
    raise ValueError(prefix + onnxio_low.last_error().decode("utf-8"))


class InferenceSession:
    """One loaded model. The session rides the shim's process-lifetime
    cache, so repeated runs never pay the load again."""

    _handle: int
    _inputs: list[str]
    _outputs: list[str]
    _input_info: list[Tensor]
    _output_info: list[Tensor]

    def __init__(self, model: bytes) -> None:
        frame = onnxio_low.open_session(model)
        if len(frame) != 9 or frame[0:1] != b"T":
            _raise_error("onnxio: open failed: ")
        self._handle = int.from_bytes(frame[1:9], "little", signed=True)
        if self._handle <= 0:
            _raise_error("onnxio: open failed: ")
        names_frame = onnxio_low.io_names(self._handle)
        if len(names_frame) == 0 or names_frame[0:1] != b"T":
            raise ValueError("onnxio: io_names failed")
        pos = 1
        nin, pos = _read_u32(names_frame, pos)
        nout, pos = _read_u32(names_frame, pos)
        self._inputs: list[str] = []
        self._outputs: list[str] = []
        self._input_info: list[Tensor] = []
        self._output_info: list[Tensor] = []
        for _ in range(nin):
            name, pos = _read_name(names_frame, pos)
            self._inputs.append(name)
            dtype, pos = _read_u32(names_frame, pos)
            ndim, pos = _read_u32(names_frame, pos)
            shape: list[int] = []
            for _ in range(ndim):
                dim, pos = _read_i64(names_frame, pos)
                shape.append(dim)
            self._input_info.append(Tensor(name=name, shape=shape, dtype=dtype))
        for _ in range(nout):
            name, pos = _read_name(names_frame, pos)
            self._outputs.append(name)
            dtype, pos = _read_u32(names_frame, pos)
            ndim, pos = _read_u32(names_frame, pos)
            shape2: list[int] = []
            for _ in range(ndim):
                dim, pos = _read_i64(names_frame, pos)
                shape2.append(dim)
            self._output_info.append(Tensor(name=name, shape=shape2, dtype=dtype))

    def input_names(self) -> list[str]:
        return list(self._inputs)

    def output_names(self) -> list[str]:
        return list(self._outputs)

    def input_info(self) -> list[Tensor]:
        """The model's expected inputs as metadata rows: name, shape and
        dtype of each, symbolic dimensions answering -1."""
        return list(self._input_info)

    def output_info(self) -> list[Tensor]:
        """The model's outputs as metadata rows, same shape as input_info."""
        return list(self._output_info)

    def run(self, inputs: list[Tensor]) -> list[Tensor]:
        """Run the model once and materialize the compatibility value lists.

        inputs are the Tensor rows in any order - the desc frame carries
        each under its own name. Answers one output Tensor per model output,
        in the model's output order. Every output also carries `raw`, the
        tensor payload bytes copied out of the engine frame.
        """
        return self._run(inputs, True)

    def run_raw(self, inputs: list[Tensor]) -> list[Tensor]:
        """Run the model once without elementwise output conversion.

        The answer rows carry the same name, shape, dtype and `raw` payload
        bytes as `run`, but `f32_values` and `i64_values` stay empty. This
        is the streaming hot path: a large float32 frame crosses as one byte
        payload instead of one Python object per element. `raw` is owned by
        the Tensor and remains valid after the run returns.
        """
        return self._run(inputs, False)

    def _run(self, inputs: list[Tensor], unpack: bool) -> list[Tensor]:
        """The shared run implementation behind `run` and `run_raw`."""
        desc = struct.pack("<I", len(inputs))
        data = b""
        for tensor in inputs:
            name_bytes = tensor.name.encode("utf-8")
            desc += struct.pack("<I", len(name_bytes)) + name_bytes
            desc += struct.pack("<II", tensor.dtype, len(tensor.shape))
            elems = 1
            for dim in tensor.shape:
                desc += struct.pack("<q", dim)
                elems *= dim
            if len(tensor.raw) > 0:
                width = 4
                if tensor.dtype == DTYPE_FLOAT64 or tensor.dtype == DTYPE_INT64:
                    width = 8
                if tensor.dtype == DTYPE_BOOL:
                    width = 1
                if len(tensor.raw) != elems * width:
                    raise ValueError("onnxio: input " + tensor.name + " byte count != shape")
                data += tensor.raw
            elif tensor.dtype == DTYPE_FLOAT32 or tensor.dtype == DTYPE_FLOAT64:
                if len(tensor.f32_values) != elems:
                    raise ValueError("onnxio: input " + tensor.name + " value count != shape")
                for fvalue in tensor.f32_values:
                    if tensor.dtype == DTYPE_FLOAT32:
                        data += struct.pack("<f", fvalue)
                    else:
                        data += struct.pack("<d", fvalue)
            else:
                if len(tensor.i64_values) != elems:
                    raise ValueError("onnxio: input " + tensor.name + " value count != shape")
                for ivalue in tensor.i64_values:
                    if tensor.dtype == DTYPE_INT64:
                        data += struct.pack("<q", ivalue)
                    elif tensor.dtype == DTYPE_INT32:
                        data += struct.pack("<i", ivalue)
                    else:
                        data += struct.pack("<b", ivalue)
        frame = onnxio_low.run(self._handle, desc, data)
        if len(frame) == 0:
            raise ValueError("onnxio: empty frame from the engine")
        if frame[0:1] == b"E":
            raise ValueError("onnxio: " + frame[1:].decode("utf-8"))
        pos = 1
        nout, pos = _read_u32(frame, pos)
        out: list[Tensor] = []
        for _ in range(nout):
            name, pos = _read_name(frame, pos)
            dtype, pos = _read_u32(frame, pos)
            ndim, pos = _read_u32(frame, pos)
            shape: list[int] = []
            elems = 1
            for _ in range(ndim):
                dim, pos = _read_i64(frame, pos)
                shape.append(dim)
                elems *= dim
            nbytes, pos = _read_u64(frame, pos)
            width = 4
            if dtype == DTYPE_FLOAT64 or dtype == DTYPE_INT64:
                width = 8
            if dtype == DTYPE_BOOL:
                width = 1
            if nbytes != elems * width or pos + nbytes > len(frame):
                raise ValueError("onnxio: output byte count != shape")
            row = Tensor(name=name, shape=shape, dtype=dtype, raw=frame[pos : pos + nbytes])
            if unpack:
                if dtype == DTYPE_FLOAT32 or dtype == DTYPE_FLOAT64:
                    for k in range(elems):
                        if dtype == DTYPE_FLOAT32:
                            row.f32_values.append(struct.unpack_from("<f", frame, pos + width * k)[0])
                        else:
                            row.f32_values.append(struct.unpack_from("<d", frame, pos + width * k)[0])
                else:
                    for k in range(elems):
                        if dtype == DTYPE_INT64:
                            row.i64_values.append(struct.unpack_from("<q", frame, pos + width * k)[0])
                        elif dtype == DTYPE_INT32:
                            row.i64_values.append(struct.unpack_from("<i", frame, pos + width * k)[0])
                        else:
                            row.i64_values.append(struct.unpack_from("<b", frame, pos + width * k)[0])
            pos += nbytes
            out.append(row)
        return out
