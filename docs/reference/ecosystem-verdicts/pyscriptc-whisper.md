# pyscriptc-whisper: the STT FFI seam verdict

The spike's question: can speech-to-text ride the FFI lane behind one thin
typed seam, with no wasm and no blockers? **Yes — proven end-to-end in both
worlds on the real workload.**

## The receipt

`/tmp/sttprog` (probe layout, not committed): a program-dir compile whose
`whisperio` composer decodes a canonical wav in compiled Python, crosses
once per utterance into vendored whisper.cpp, and prints the transcript of
whisper.cpp's own `samples/jfk.wav` against `ggml-tiny.en.bin`:

```
pcm bytes: 352000
transcript: And so my fellow Americans ask not what your country can do for
you, ask what you can do for your country.
```

**byte-identical** between the static compiled binary (6.9 MB) and the
CPython twin (ctypes against a shared build of the same shim + whisper.cpp
sources). Model files are data addressed by path — a static binary reads
them off the filesystem exactly as the interpreter does, so the GB-class
model artifacts never touch the compile.

## The seam shape (the spike's design, confirmed)

- **One coarse crossing per utterance**: `transcribe(model_path, pcm) -> bytes`
  — audio in, transcript out. Boundary cost is noise by construction.
- **The shim speaks exactly one wire format**: signed-16bit PCM, 16kHz mono —
  the only format whisper.cpp consumes. Wav decoding and chunk walking live
  in the compiled-Python composer (`pcm16_of_wav`); resampling stays the
  consumer's explicit choice (the composer raises on non-16kHz input rather
  than silently degrading).
- **The context memoizes on the model path inside the shim** — reloading a
  GB-class model per utterance would be the one cost that is not noise.
- **The frame protocol**: 'T'-prefixed transcript or 'E'-prefixed error
  string, so the composer never confuses the two.

## Recipes the lane learned (all new, all load-bearing)

1. **C++ dependencies link through the archives-as-objects path.** zig cc
   cannot resolve `-lstdc++` (zig ships libc++, the wrong ABI for
   gcc-compiled objects), but passing `libstdc++.a`/`libgcc.a`/`libgcc_eh.a`
   straight on the link line as vendored `objects` entries links clean. The
   validator requires manifest-relative paths, so the runtime archives are
   vendored under `vendor/lib/` — a gcc-11-shaped caveat consumers on other
   toolchains must rebuild for.
2. **Build ggml with `-DGGML_OPENMP=OFF`.** The default OpenMP build drags
   in the GOMP runtime; disabling it removes a whole dependency family for
   zero cost at whisper.cpp's thread count.
3. **Packages compile as program directories, not PYTHONPATH singles.** A
   consumer importing a pure-Python composer package must be compiled as a
   program dir (`compile <dir>` with `__main__.py` + the package tree
   inside). Single-file compiles route sibling package modules to the
   island lane — and the failure is cryptic (`PS2003: str is not lowered`
   off a perfectly typed function) rather than a clear import error. The
   composer-over-ffi-module two-layer shape itself compiles fine once the
   layout is right — no compiler bug, but the diagnostic is a trap.
4. **The ctypes twin wants a small parallel ABI.** The ps_abi PsBuf handoff
   is meaningless to ctypes, so the shim exports a second spelling
   (`_shim` returning a malloc'd frame + `_free`) sharing one static core —
   ~15 lines for a real CPython debug path.
5. **`str.decode` kwargs don't lower** (`errors="replace"` fences) — plain
   `.decode("utf-8")` only.

## What v1 is and is not

In: tiny/base/small whisper-family models as data files, English or
multilingual, greedy decoding, 4 threads, memoized context, wav convenience.
Out (honest scope, not walls): resampling, mic capture, streaming/chunked
transcription, parakeet via the sherpa-onnx adapter (the quality-path
sibling — same seam shape, separate adapter), the vendored-archive matrix
for non-x86_64-linux targets.

## Binary honesty

libstdc++/libgcc are vendored from the build host's gcc-11 runtime; the
archives are not redistributable-neutral across distros — a produced binary
is fully static and correct, but the *build* is host-shaped. The long-term
answer is rebuilding whisper.cpp + its C++ runtime from source in the
adapter build (zig c++ or a pinned toolchain), which is build-engineering,
not a design change.
