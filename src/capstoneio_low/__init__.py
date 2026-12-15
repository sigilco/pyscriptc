"""capstoneio_low: the one-call capstone disassembly surface.

CPython twin of the FFI adapter - drives the shared-library build of the
same capstone sources through ctypes, so the composer in `capstoneio`
sees byte-identical behavior in both worlds. The shared object is a
build-time artifact of the adapter lane; CAPSTONEIO_SHARED names its path
when it is not beside the package.
"""

import ctypes
import os


def _load() -> ctypes.CDLL:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = []
    env = os.environ.get("CAPSTONEIO_SHARED")
    if env:
        candidates.append(env)
    candidates.append(os.path.join(here, "libcapstone-shim.so"))
    candidates.append("libcapstone-shim.so")
    for path in candidates:
        if os.path.exists(path) or path == "libcapstone-shim.so":
            try:
                return ctypes.CDLL(path)
            except OSError:
                continue
    raise ValueError(
        "capstoneio_low: the shared capstone shim is not built; "
        "build it from packaging/adapters/pyscriptc-capstone "
        "or set CAPSTONEIO_SHARED"
    )


_LIB = None


def disassemble_raw(arch: int, mode: int, addr: int, code: bytes) -> bytes:
    global _LIB
    if _LIB is None:
        _LIB = _load()
        _LIB.ps_capstone_disassemble_shim.restype = ctypes.c_void_p
        _LIB.ps_capstone_disassemble_shim.argtypes = [
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_int64),
        ]
        _LIB.ps_capstone_disassemble_free.argtypes = [ctypes.c_void_p]
    out_len = ctypes.c_int64(0)
    ptr = _LIB.ps_capstone_disassemble_shim(arch, mode, addr, len(code), code, ctypes.byref(out_len))
    frame = ctypes.string_at(ptr, out_len.value)
    _LIB.ps_capstone_disassemble_free(ptr)
    return frame
