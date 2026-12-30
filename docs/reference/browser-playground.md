---
title: Browser playground
description: Client-side WASM compiler subset and its limits.
---

# Browser playground

The `/playground/` site compiles typed Python fully in the browser.
The existing pyscriptc frontend runs under Pyodide, a pinned wasm-only LLVM ir2obj artifact turns the emitted LLVM into a wasm object, pinned wasm-ld links it, and the resulting WASI preview1 module runs in a browser worker.
No server receives source, LLVM, compiler work, or program output.
After the explicit compiler load, live preview is enabled by default; edits are debounced before compile and run, and the toggle can disable automatic compilation.

The first activation is explicit because the compiler assets are large.
Compressed static compiler assets are about 14.4 MiB; with compressed Pyodide transfer the first activation is estimated at 20.5 MiB.
Assets are hash-verified and reused through the browser cache where available.

## Supported subset

The browser profile accepts one user-authored Python module for `wasm32-wasi-musl` and stops at standalone LLVM before linking.
It supports the same wasm-safe typed compute and data surface as the host wasm target, including compiler-supported stdlib modules that do not require unavailable operating-system services.

The browser profile does not support the CPython island, FFI, delegates, subprocesses, sockets, dynamic loading, second-thread threading, package installation, project discovery, or arbitrary imports.
Filesystem access is limited to an ephemeral in-memory `/workspace` preopen for each execution worker.
Compiler inference/checker integration that depends on host checker processes is outside the first browser profile.


## Compiler port boundary

The browser compiler kernel is the existing source-lowering and LLVM-emission path.
Host toolchain adaptation is explicitly outside that kernel: `pyscriptc.embed`, `pyscriptc.rtcache`, `pyscriptc.zigshim`, and their dependency modules load lazily only when the host linker or island runtime-pack path invokes them.
A browser `compile_source` call therefore imports the lowering/emission modules without importing the host subprocess, runtime-pack, cache, FFI-manifest-parser, mobile-toolchain, or zig-shim plane. The API lowers the caller's source string directly rather than staging it through a temporary file, so the single-module browser input plane is in-memory rather than host-filesystem-backed. It also passes an explicit default config model, so a `pyproject.toml`, `pyscriptc.toml`, or PEP 723 block visible to the host/Pyodide filesystem cannot change browser compilation policy; TOML/project discovery stays in the host-only `pyscriptc.config` plane.
Mobile target-family classification lives in the small `pyscriptc.targetfamilies` kernel module; the mobile clang/sysroot toolchain adapter is imported lazily only for mobile targets. FFI type vocabulary lives in `pyscriptc.ffitypes`; the manifest parser, TOML/filesystem validation, and host manifest loading stay outside the browser kernel because browser compilation always passes an empty FFI list.
Textual LLVM emission lives in `pyscriptc.emit.llvm._emitter`; the host subprocess/sysroot link driver loads lazily only through the host toolchain port, and DWARF metadata emission loads only when debug output is requested. The browser toolchain worker is the WASM implementation of that toolchain port; it receives LLVM and performs the fixed LLVM optimization/object-emission pipeline plus wasm-ld process-equivalent work inside browser workers rather than through Python subprocesses.

## Self-hosting inventory

`docs/superpowers/plans/browser-kernel-selfhost-inventory.json` is the machine-readable inventory for moving browser-kernel modules off the Pyodide compatibility plane.
It is distilled from `pyscriptc assess src/pyscriptc --json --skip-check` by `packaging/wasm/build_selfhost_inventory.py` and filtered through the same inclusion and host-only exclusion rules as the browser compiler payload.

The current inventory covers 173 kernel modules: 9 native-ready, 86 mixed, 76 compatibility-plane, and 2 empty package modules.
Across those modules, 1,142 of 3,141 assessed definitions are already native, while 1,989 definitions still carry at least one fence; the native-definition share is a progress measure, not a claim that the mixed modules can already self-compile.
The largest fence clusters are the restlower registry, coroutine lowering, ndarray emission/lowering, tuple keys, class lowering, and the main lowerer, so those are the kernel areas that gate meaningful WASM self-hosting rather than the already-excluded host toolchain plane.

Regenerate the inventory after changing kernel module boundaries or retiring self-host fences:

```bash
uv run pyscriptc assess src/pyscriptc --json --skip-check > /tmp/pyscriptc-assess.json
uv run python packaging/wasm/build_selfhost_inventory.py \
  --assess /tmp/pyscriptc-assess.json \
  --output docs/superpowers/plans/browser-kernel-selfhost-inventory.json
```

## Runtime assets

`packaging/wasm/build_compiler_payload.py` builds the zstd-compressed Python payload from the same `src/pyscriptc` tree used by the host compiler, excluding runtime C sources because the browser uses prebuilt objects. It also excludes host-only CLI, project/dependency, checker-subprocess, packaging, cache, MIR, coverage-report, typed-IR-hash, island-runtime, config-filesystem, FFI-manifest-parser, mobile-toolchain, LLVM-link-driver, debug-metadata, and toolchain-shim modules because the browser kernel never invokes those planes. Fence-family classification needed by browser diagnostics lives in the small `pyscriptc.fencefamilies` kernel module rather than the host coverage-report plane.
`packaging/wasm/build_runtime_pack.py` builds the zstd-compressed wasm-safe runtime object pack with the same target flags and source exclusions as the host wasm link driver.
`packaging/wasm/fetch_toolchain_assets.py` downloads and verifies the pinned upstream wasm-ld, sysroot and memfs inputs. `packaging/wasm/llvm_ir2obj.cpp` is the fixed-pipeline LLVM driver source behind the pinned ir2obj artifact, and `packaging/wasm/build_ir2obj_asset.py` rebuilds the pinned asset from a wasm-only LLVM build tree.
`packaging/wasm/build_sysroot_pack.py` builds the reduced WASI sysroot containing only the linker inputs needed for LLVM-generated objects.

The compressed asset test verifies size and SHA-256 pins after zstd decompression. The toolchain worker decodes zstd with the pinned `zstddec` WASM decoder.
`docs/superpowers/plans/wasm-compiler-spike-receipt.json` records the first local browser timing receipt. `docs/superpowers/plans/wasm-compiler-payload-receipt.json` records the zstd payload-minimization receipt. `docs/superpowers/plans/wasm-compiler-live-preview-receipt.json` records the live-preview latency receipt.
