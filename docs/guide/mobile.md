---
title: Mobile apps
description: Compile Python into a static library and link it into an iOS or Android app.
---

pyscriptc can compile a Python module into a static library that a native iOS or Android app links and calls.
The library mode exists because a phone app has no use for a standalone binary: the app itself is the executable, and the compiled Python rides inside it as `libpyscriptc.a`.

## The three targets

```bash
pyscriptc compile hello.py --emit lib --target aarch64-apple-ios-simulator -o lib
pyscriptc compile hello.py --emit lib --target aarch64-apple-ios -o lib
pyscriptc compile hello.py --emit lib --target aarch64-linux-android -o lib
```

`-o` names a directory that receives three files: `libpyscriptc.a`, `pyscriptc.h` and `module.modulemap`.
The simulator target builds and links from a macOS host with no extra setup.
The device target needs Xcode.
The Android target needs the NDK and refuses to start without one: point `PYSC_ANDROID_NDK` at the NDK root (the directory that contains `toolchains/llvm/prebuilt`), and optionally set `PYSC_ANDROID_API` (24 by default).

## Calling it from the app

The exported surface is the entry pair `pyscriptc_init` and `pyscriptc_main`, plus the exception introspection triple `ps_bind_pending`/`ps_bind_name`/`ps_bind_message` with its `ps_bind_clear` - the host reads a parked raise through them.
Everything else is hidden at compile time (`-fvisibility=hidden`), so the archive cannot leak the runtime namespace into the app's symbol table.

```c
#include "pyscriptc.h"

if (pyscriptc_main() != 0) {
    /* the module raised or exited nonzero */
}
```

`pyscriptc_init()` sets up the per-process runtime state (the argv list is empty in a library); it is idempotent.
`pyscriptc_main()` is the module entry: runtime init, the exception table, the module globals, then the module's own entry. It returns 0 on success.
Call `pyscriptc_init()` yourself when the host drives the runtime without the module entry; `pyscriptc_main()` already calls it.

A Swift app imports the same pair through the `module.modulemap` beside the archive.
Link the archive into the app target, add the header search path, and `import pyscriptc` gives both functions.

## Exported functions

Top-level functions annotated with the scalar types (`int`, `float`, `bool`, `str`, `bytes`) export as flat `ps_export_<name>` symbols beside the entry pair, with their prototypes in `pyscriptc.h`.
The scalar calling convention is the one `--emit binding` already documents: strings and bytes cross as `ps_bind_str` pointer-length pairs, `int` as `int64_t`, `float` as `double`, `bool` as `int32_t`.

Input buffers are copied into runtime-owned storage because the compiled code may retain a value; result buffers are copied into caller-owned storage and released with `ps_bind_free`.
Every exported call runs inside a runtime exception guard: a raising call parks the exception instead of crashing the host, and the host reads it through `ps_bind_pending()`, `ps_bind_name()` and `ps_bind_message()`, clearing it with `ps_bind_clear()`.

The header also stamps the compiler release as `PYSCRIPTC_VERSION` so a consumer can pin its contract — there is no compatibility promise across releases (#2368).
A function routed to the island plane cannot cross the boundary, so it drops out of the export list with a note instead of refusing the archive.

## What a mobile target refuses

- `--emit bin` and `--run` fail on every mobile triple with `PS4101` (see `pyscriptc explain PS4101`). `--emit lib` works on desktop triples too; see [Desktop embedding](/guide/desktop-library/).
- `--driver zig` is refused for a library build: zig bundles neither bionic nor the Apple SDKs, so the build compiles through clang with an explicit sysroot.
- `subprocess`, `asyncio.create_subprocess_exec`, `os.open` and the other raw file-descriptor calls stop the compile with the mobile reason (`PS2001`), because the runtime files that implement them are left out of the mobile archive. A call that compiled anyway would only fail later, as an undefined symbol at link.
- The loop's two hooks into the async subprocess records are no-ops on a mobile target, so `asyncio` itself (sleep, gather, tasks) still works there; only the child processes are missing.

## Android page-size rule

An Android app links the archive into a shared object, and that link carries the 16 KB alignment flags Google Play requires for Android 15+:

```bash
-Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384
```

The archive itself has no program headers, so the flags belong to the consumer's link line.
`pyscriptc` prints this reminder after every Android archive build.

## Not in the library yet

Distribution packaging (XCFramework, AAR, SPM binary target), generated Swift and Kotlin bindings, and host callbacks are separate follow-up work; this page documents the archive and its calling convention.
