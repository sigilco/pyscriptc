"""onnxio_low: the byte-frame ONNX Runtime crossings.

CPython twin of the FFI adapter - drives the shared-library build of the
same shim through ctypes, so the composer in `onnxio` sees byte-identical
behavior in both worlds. The shared object is a build-time artifact of the
adapter lane; ONNXIO_SHARED names its path when it is not beside the
package. ONNXRUNTIME_LIB names the runtime library the shim dlopens.
"""

import ctypes
import os


def _load() -> ctypes.CDLL:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = []
    env = os.environ.get("ONNXIO_SHARED")
    if env:
        candidates.append(env)
    candidates.append(os.path.join(here, "libort-shim.so"))
    candidates.append("libort-shim.so")
    for path in candidates:
        if os.path.exists(path) or path == "libort-shim.so":
            try:
                return ctypes.CDLL(path)
            except OSError:
                continue
    raise ValueError(
        "onnxio_low: the shared ort shim is not built; "
        "build it from packaging/adapters/pyscriptc-onnxruntime "
        "or set ONNXIO_SHARED"
    )


_LIB = None


def _lib() -> ctypes.CDLL:
    global _LIB
    if _LIB is None:
        lib = _load()
        lib.ps_ort_open_session_ct.restype = ctypes.c_int64
        lib.ps_ort_open_session_ct.argtypes = [ctypes.c_int64, ctypes.c_char_p]
        lib.ps_ort_input_count_ct.restype = ctypes.c_int64
        lib.ps_ort_input_count_ct.argtypes = [ctypes.c_int64]
        lib.ps_ort_output_count_ct.restype = ctypes.c_int64
        lib.ps_ort_output_count_ct.argtypes = [ctypes.c_int64]
        lib.ps_ort_last_error_ct.restype = ctypes.c_void_p
        lib.ps_ort_last_error_ct.argtypes = [ctypes.POINTER(ctypes.c_int64)]
        lib.ps_ort_io_names_ct.restype = ctypes.c_void_p
        lib.ps_ort_io_names_ct.argtypes = [ctypes.c_int64, ctypes.POINTER(ctypes.c_int64)]
        lib.ps_ort_run_ct.restype = ctypes.c_void_p
        lib.ps_ort_run_ct.argtypes = [
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_char_p,
            ctypes.c_int64,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_int64),
        ]
        lib.ps_ort_free.restype = None
        lib.ps_ort_free.argtypes = [ctypes.c_void_p]
        _LIB = lib
    return _LIB


def open_session(model: bytes) -> bytes:
    handle = _lib().ps_ort_open_session_ct(len(model), model)
    frame = b"T" if handle > 0 else b"E"
    return frame + int(handle).to_bytes(8, "little", signed=True)


def input_count(handle: int) -> bytes:
    count = _lib().ps_ort_input_count_ct(handle)
    frame = b"T" if count >= 0 else b"E"
    return frame + int(count).to_bytes(8, "little", signed=True)


def output_count(handle: int) -> bytes:
    count = _lib().ps_ort_output_count_ct(handle)
    frame = b"T" if count >= 0 else b"E"
    return frame + int(count).to_bytes(8, "little", signed=True)


def last_error() -> bytes:
    lib = _lib()
    out_len = ctypes.c_int64(0)
    p = lib.ps_ort_last_error_ct(ctypes.byref(out_len))
    data = ctypes.string_at(p, out_len.value)
    lib.ps_ort_free(p)
    return data


def io_names(handle: int) -> bytes:
    lib = _lib()
    out_len = ctypes.c_int64(0)
    p = lib.ps_ort_io_names_ct(handle, ctypes.byref(out_len))
    data = ctypes.string_at(p, out_len.value)
    lib.ps_ort_free(p)
    return data


def run(handle: int, desc: bytes, data: bytes) -> bytes:
    lib = _lib()
    out_len = ctypes.c_int64(0)
    p = lib.ps_ort_run_ct(handle, len(desc), desc, len(data), data, ctypes.byref(out_len))
    frame = ctypes.string_at(p, out_len.value)
    lib.ps_ort_free(p)
    return frame
