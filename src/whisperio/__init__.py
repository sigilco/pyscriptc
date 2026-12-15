"""whisperio: speech-to-text, compilable and CPython-debuggable.

The package shape every pyscriptc ecosystem package follows: the same
`import whisperio` runs on CPython and lowers when compiling with
`--ffi packaging/adapters/pyscriptc-whisper/ffi.toml`. The seam is the
spike's thin typed shape: one coarse crossing per utterance, audio in,
transcript out - the boundary cost is noise by construction.

The composer owns the audio massaging: wav bytes decode to the PCM16
16kHz mono the shim consumes, and anything else (resampling, mic
capture) is the consumer's lane in both worlds. Model files are data
addressed by path - a static binary reads them off the filesystem the
same as the interpreter does.
"""

from __future__ import annotations

import struct

import whisperio_low


def pcm16_of_wav(wav: bytes) -> bytes:
    """The PCM16 payload of a canonical mono 16kHz wav.

    The canonical shape is the one every recorder and `whisper.cpp`'s
    own examples emit: 44-byte RIFF header, 16-bit PCM, mono. Anything
    else raises - resampling is the consumer's explicit choice, not a
    silent degradation.
    """
    if len(wav) < 44 or wav[0:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise ValueError("whisperio: not a RIFF/WAVE buffer")
    channels = struct.unpack("<H", wav[22:24])[0]
    rate = struct.unpack("<I", wav[24:28])[0]
    bits = struct.unpack("<H", wav[34:36])[0]
    if channels != 1:
        raise ValueError(f"whisperio: wav is {channels}-channel, expected mono")
    if rate != 16000:
        raise ValueError(f"whisperio: wav is {rate}Hz, expected 16000 - resample first")
    if bits != 16:
        raise ValueError(f"whisperio: wav is {bits}-bit, expected 16")
    # The data chunk does not always start at 44 (a LIST chunk can sit
    # between fmt and data): walk the chunks honestly.
    pos = 12
    while pos + 8 <= len(wav):
        tag = wav[pos : pos + 4]
        size = struct.unpack("<I", wav[pos + 4 : pos + 8])[0]
        if tag == b"data":
            return wav[pos + 8 : pos + 8 + size]
        pos += 8 + size + (size & 1)
    raise ValueError("whisperio: no data chunk in the wav")


def transcribe(model_path: str, pcm: bytes) -> str:
    """One utterance: PCM16 16kHz mono bytes in, the transcript out.

    The seam the spike scoped: utterance-per-crossing, so the boundary
    cost is noise by construction. The model context memoizes inside
    the shim, so repeat calls against the same model pay no reload.
    """
    if not pcm:
        raise ValueError("whisperio: the pcm buffer is empty")
    out = whisperio_low.transcribe_raw(model_path, pcm)
    if out[:1] == b"E":
        raise ValueError("whisperio: " + out[1:].decode("utf-8").strip())
    if out[:1] != b"T":
        raise ValueError("whisperio: the adapter answered a malformed frame")
    return out[1:].decode("utf-8").strip()


def transcribe_wav(model_path: str, wav: bytes) -> str:
    """The wav-shaped convenience: decode then transcribe."""
    return transcribe(model_path, pcm16_of_wav(wav))
