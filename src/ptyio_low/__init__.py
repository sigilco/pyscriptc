"""ptyio_low: the posix pty shim surface.

CPython twin of the FFI adapter - drives the shared-library build of the
same shim through ctypes, so the composer in `ptylib` sees byte-identical
behavior in both worlds. The shared object is a build-time artifact of
the adapter lane; PTYIO_SHARED names its path when it is not beside the
package.
"""

import ctypes
import os


def _load() -> ctypes.CDLL:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = []
    env = os.environ.get("PTYIO_SHARED")
    if env:
        candidates.append(env)
    candidates.append(os.path.join(here, "libpty-shim.so"))
    candidates.append("libpty-shim.so")
    for path in candidates:
        if os.path.exists(path) or path == "libpty-shim.so":
            try:
                return ctypes.CDLL(path)
            except OSError:
                continue
    raise ValueError(
        "ptyio_low: the shared pty shim is not built; "
        "build it from packaging/adapters/pyscriptc-pty "
        "or set PTYIO_SHARED"
    )


_LIB = None


def _lib() -> ctypes.CDLL:
    global _LIB
    if _LIB is None:
        _LIB = _load()
        _LIB.ps_pty_spawn_shim.restype = ctypes.c_void_p
        _LIB.ps_pty_spawn_shim.argtypes = [
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_int64),
        ]
        _LIB.ps_pty_read_shim.restype = ctypes.c_void_p
        _LIB.ps_pty_read_shim.argtypes = [
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.POINTER(ctypes.c_int64),
        ]
        _LIB.ps_pty_reap_shim.restype = ctypes.c_void_p
        _LIB.ps_pty_reap_shim.argtypes = [ctypes.POINTER(ctypes.c_int64)]
        _LIB.ps_pty_free.argtypes = [ctypes.c_void_p]
        _LIB.ps_pty_write.restype = ctypes.c_int64
        _LIB.ps_pty_write.argtypes = [ctypes.c_int64, ctypes.c_int64, ctypes.c_char_p]
        _LIB.ps_pty_resize.restype = ctypes.c_int64
        _LIB.ps_pty_resize.argtypes = [ctypes.c_int64, ctypes.c_int64, ctypes.c_int64]
        _LIB.ps_pty_close.restype = ctypes.c_int64
        _LIB.ps_pty_close.argtypes = [ctypes.c_int64]
        _LIB.ps_pty_kill.restype = ctypes.c_int64
        _LIB.ps_pty_kill.argtypes = [ctypes.c_int64, ctypes.c_int64]
        _LIB.ps_pty_kill_group.restype = ctypes.c_int64
        _LIB.ps_pty_kill_group.argtypes = [ctypes.c_int64, ctypes.c_int64]
    return _LIB


def spawn_pty(cols: int, rows: int, blob: bytes) -> bytes:
    lib = _lib()
    out_len = ctypes.c_int64(0)
    ptr = lib.ps_pty_spawn_shim(cols, rows, len(blob), blob, ctypes.byref(out_len))
    frame = ctypes.string_at(ptr, out_len.value)
    lib.ps_pty_free(ptr)
    return frame


def read_pty(master: int, bufsize: int) -> bytes:
    lib = _lib()
    out_len = ctypes.c_int64(0)
    ptr = lib.ps_pty_read_shim(master, bufsize, ctypes.byref(out_len))
    data = ctypes.string_at(ptr, out_len.value)
    lib.ps_pty_free(ptr)
    return data


def reap_pty() -> bytes:
    lib = _lib()
    out_len = ctypes.c_int64(0)
    ptr = lib.ps_pty_reap_shim(ctypes.byref(out_len))
    frame = ctypes.string_at(ptr, out_len.value)
    lib.ps_pty_free(ptr)
    return frame


def write_pty(master: int, data: bytes) -> int:
    return int(_lib().ps_pty_write(master, len(data), data))


def resize_pty(master: int, cols: int, rows: int) -> int:
    return int(_lib().ps_pty_resize(master, cols, rows))


def close_pty(master: int) -> int:
    return int(_lib().ps_pty_close(master))


def kill_pty(pid: int, sig: int) -> int:
    return int(_lib().ps_pty_kill(pid, sig))


def kill_group_pty(pid: int, sig: int) -> int:
    return int(_lib().ps_pty_kill_group(pid, sig))
