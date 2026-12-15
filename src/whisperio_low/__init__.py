"""whisperio_low: the one-call whisper.cpp transcription surface.

CPython twin of the FFI adapter - drives the shared-library build of the
same whisper.cpp sources through ctypes, so the composer in `whisperio`
sees byte-identical behavior in both worlds. The shared object is a
build-time artifact of the adapter lane (cmake -DBUILD_SHARED_LIBS=ON);
WHISPERIO_SHARED names its path when it is not beside the package.
"""

from __future__ import annotations

import ctypes
import os


def _load() -> ctypes.CDLL:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = []
    env = os.environ.get("WHISPERIO_SHARED")
    if env:
        candidates.append(env)
    candidates.append(os.path.join(here, "libwhisper-shim.so"))
    candidates.append("libwhisper-shim.so")
    for path in candidates:
        if os.path.exists(path) or path == "libwhisper-shim.so":
            try:
                return ctypes.CDLL(path)
            except OSError:
                continue
    raise ValueError(
        "whisperio_low: the shared whisper shim is not built; "
        "build it from packaging/adapters/pyscriptc-whisper (see README) "
        "or set WHISPERIO_SHARED"
    )


_LIB = None


def transcribe_raw(model_path: str, pcm: bytes) -> bytes:
    global _LIB
    if _LIB is None:
        _LIB = _load()
        _LIB.ps_whisper_transcribe_shim.restype = ctypes.c_void_p
        _LIB.ps_whisper_transcribe_shim.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_int64,
            ctypes.POINTER(ctypes.c_int64),
        ]
        _LIB.ps_whisper_transcribe_free.argtypes = [ctypes.c_void_p]
    out_len = ctypes.c_int64(0)
    ptr = _LIB.ps_whisper_transcribe_shim(model_path.encode("utf-8"), pcm, len(pcm), ctypes.byref(out_len))
    if not ptr:
        raise ValueError("whisperio_low: the shim answered null")
    try:
        return ctypes.string_at(ptr, out_len.value)
    finally:
        _LIB.ps_whisper_transcribe_free(ptr)
