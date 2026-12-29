---
title: Desktop embedding
description: Compile Python into a static library a desktop program links and calls, or a WASI reactor a web page instantiates.
---

`--emit lib` works on desktop triples the same way it works on [mobile](/guide/mobile/): the output directory receives `libpyscriptc.a`, `pyscriptc.h` and `module.modulemap`.

```bash
pyscriptc compile hello.py --emit lib -o lib
pyscriptc compile hello.py --emit lib --target x86_64-windows-gnu -o lib
```

With no `--target` the build is a host build.
Non-wasm desktop cross triples the binary lane accepts work too, through the same zig `-target` mechanism. The wasm library lane uses the pinned wasi-sdk instead, because the browser objects need its sysroot and exception-handling ABI.

## The consumer story

A desktop program links the archive and calls the same two exported functions, `pyscriptc_init` and `pyscriptc_main`.
Everything else is hidden at compile time, so the archive does not leak the runtime namespace into the consumer's symbol table.

```c
#include "pyscriptc.h"

int main(void) {
    return pyscriptc_main();
}
```

```bash
cc consumer.c -I lib lib/libpyscriptc.a -lm -lpthread -o consumer
```

The consumer links the same system libraries the binary link does (`-lm`, `-lpthread`, and `-lcurl -lz` when the program uses the HTTP surface).

## A library a web page can call

`--target wasm32-wasi-musl` builds the same archive and also links it into `libpyscriptc.wasm`, a WASI preview1 reactor module:

```bash
pyscriptc compile kernels.py --emit lib --target wasm32-wasi-musl -o lib
```

A reactor has no command entry point. Instantiate it, run `_initialize()` once for the libc setup, then run `ps_bind_init()` once for the module entry. Typed functions export as `ps_export_<name>`; `ps_bind_pending`, `ps_bind_name`, `ps_bind_message` and `ps_bind_clear` carry exceptions across the ABI, and result and input storage owned by the caller is allocated with `ps_bind_alloc` and released with `ps_bind_free`.

```js
const bytes = await fetch("libpyscriptc.wasm").then((r) => r.arrayBuffer());
const missing = (name) => () => {
  throw new Error(`WASI ${name} is not implemented`);
};
let instance;
const wasi = {
  clock_time_get: missing("clock_time_get"),
  fd_close: missing("fd_close"),
  fd_seek: missing("fd_seek"),
  fd_write: missing("fd_write"),
  proc_exit: missing("proc_exit"),
  random_get: (ptr, len) => {
    const out = new Uint8Array(instance.exports.memory.buffer, ptr, len);
    for (let offset = 0; offset < len; offset += 65536) {
      crypto.getRandomValues(out.subarray(offset, offset + 65536));
    }
    return 0;
  },
};
({ instance } = await WebAssembly.instantiate(bytes, {
  wasi_snapshot_preview1: wasi,
}));
instance.exports._initialize();
instance.exports.ps_bind_init();
console.log(instance.exports.ps_export_add(20n, 22n)); // 42n
```

The stub above is enough only for pure compute exports: `random_get` is real because libc initializes stack protection during `_initialize`, while the other calls fail loudly if the module reaches them. A module that reads files, writes output, uses randomness or reads clocks needs a real WASI preview1 host implementation in the page; browsers do not provide one. The exact import list depends on the program and is visible with `WebAssembly.Module.imports`. The example covers numeric scalar exports; `str` and `bytes` cross in the `ps_bind_str` layout documented in `pyscriptc.h`, using `ps_bind_alloc` and `ps_bind_free` for their input and output records; there is no generated JavaScript convenience wrapper yet. WebAssembly `i64` values cross as BigInt in JavaScript, so integer arguments, results and the `len` argument to `ps_bind_alloc` use `n` literals. `wasm32-wasip2` and `wasm32-wasip3` are component targets, not this browser-reactor lane.

The wasm archive omits the runtime objects that have no preview1 meaning: subprocesses, dynamic loading, sockets and the embedded-island fallback. A program whose typed export uses one of those surfaces is refused before any archive is written, using the same target diagnostics as an executable wasm build.

### Event-loop turns in the wasm reactor

The reactor ABI is turn-taking: the host calls `_initialize`, `ps_bind_init` or one typed export, the module runs that call, and control returns to the host before the host can process another event. There is no continuation ABI that lets an exported call suspend, wait for a later host callback and resume, so an export that waits on host progress which can only happen after the export returns deadlocks by construction; that state is outside the supported embedding surface today.

This differs from tasks inside a `wasm32-wasi-musl` command module. `asyncio.create_task`, `asyncio.sleep` and the cooperative queue and lock primitives run inside the module's own scheduler, so a task waiting for a later internal task can complete in the same `_start` turn. The boundary is host progress: WASI preview1 in this lane has no sockets, subprocesses or user threads, and the poller is a stub, so supported programs cannot wait on external host events. A future host-event import must either expose an explicit continuation/turn protocol or refuse the suspension; silently treating the host callback as ordinary asyncio IO would create exactly this deadlock shape.

## The island caveat

When the program falls back to the island plane, the archive embeds the host CPython the same way a fallback binary does.
`ps_island.o` joins the archive and `pyscriptc` prints a note: the consumer must link the host libpython itself, with the same line the binary link uses.
A cross compile of an island-carrying program refuses, exactly as the binary lane refuses, because the embedded interpreter is the build host's own.

## What this is not

`libpyscriptc.a` is not `libpython`.
There is no eval entry point and no runtime type objects; embedding means compiling the Python ahead of time and calling the typed entry points the header exports.
The ABI is unstable inside the 0.x line and versioned per release: pin the consumer to the exact pyscriptc release that built the archive, and rebuild both together.
