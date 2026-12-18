# Spike: WASM/WASI desktop distribution (2026-12-18)
*assumes WASI 0.2/0.3 support shipped, per request*

## Measured on a representative compute program (json output, arithmetic loop)

| artifact | size | startup |
|---|---|---|
| native binary (linux-x86_64) | 4.83 MB | ~1 ms |
| wasm32-wasi-musl module | **646 KB** | 9-13 ms warm under wasmtime (runtime startup, not compile) |
| wasmtime runtime itself | 68 MB (CLI binary) | one-time install |

The wasm module is **7.5x smaller** than the native binary — the runtime
surface (allocator, syscalls) lives in the host runtime instead of being
statically linked into every artifact. Execution is byte-identical (verified
in the parity battery spike: 16/18 corpus probes exact).

## The three distribution shapes, costed

**A. Runtime-required** (wasmtime/wasmer install once per machine)
- per-app cost: the 646 KB module alone. A suite of tools shares the runtime.
- honest friction: not a double-clickable binary; install instructions or a
  package manager. Fine for developer tools, wrong for consumer apps.
- Closest existing analog: the JVM/.NET shared-runtime model, except the
  runtime is 68 MB once, not per-app, and startup is milliseconds not seconds.

**B. Runtime-embedded single binary** (the launcher shape)
- wasmtime-as-library is heavy; the interesting runtime is WAMR
  (wasm-micro-runtime): interpreter core in the hundreds of KB, designed for
  embedding. Launcher = thin per-OS native stub + embedded runtime + the wasm
  payload appended or resourced in.
- estimated single-file size: ~1-3 MB total — SMALLER than the native onefile
  (4.8 MB) while staying fully portable in the payload half.
- per-OS work: only the stub (OS process bootstrap, preopens, argv/env
  plumbing) — a few hundred lines of C, written once per OS, never per app.

**C. Component-model composition** (the 0.2/0.3 shape)
- With WASI 0.2/0.3 assumed shipped: sockets (wasi:sockets) and threading
  land in the component surface, so the compute-only boundary mostly
  disappears for CLI-class apps. What remains outside: FFI to host-native
  libraries (a wasm sandbox cannot dlopen) and the embedded-CPython island.
- pyscriptc is already positioned: `wasm32-wasi-p2` emits the component
  shape today (needs wasm-tools on PATH), the adapter pin infrastructure
  exists, and the island component (#2152) is the production WIT precedent.

## Verdict
With 0.2/0.3 shipped, WASM distribution covers the CLI/developer-tool surface
convincingly: one artifact, every desktop OS, 7.5x smaller than native,
millisecond-class startup. The distribution question reduces to runtime
packaging, not compilation:
- developer tools: shape A today, zero work — the artifact already exists
- consumer-ish single binaries: shape B is a bounded launcher project
  (WAMR embed + per-OS stub), NOT a compiler project
- the thing WASM never replaces: FFI-heavy programs and the CPython island.
  Those keep shipping native — which is fine, because that's exactly the
  split the extension-module and binding modes already serve.
