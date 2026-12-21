---
title: Desktop embedding
description: Compile Python into a static library a desktop C or Rust program links and calls.
---

`--emit lib` works on desktop triples the same way it works on [mobile](/guide/mobile/): the output directory receives `libpyscriptc.a`, `pyscriptc.h` and `module.modulemap`.

```bash
pyscriptc compile hello.py --emit lib -o lib
pyscriptc compile hello.py --emit lib --target x86_64-windows-gnu -o lib
```

With no `--target` the build is a host build.
Any desktop cross triple the binary lane accepts works too, through the same zig `-target` mechanism.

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

## The island caveat

When the program falls back to the island plane, the archive embeds the host CPython the same way a fallback binary does.
`ps_island.o` joins the archive and `pyscriptc` prints a note: the consumer must link the host libpython itself, with the same line the binary link uses.
A cross compile of an island-carrying program refuses, exactly as the binary lane refuses, because the embedded interpreter is the build host's own.

## What this is not

`libpyscriptc.a` is not `libpython`.
There is no eval entry point and no runtime type objects; embedding means compiling the Python ahead of time and calling the typed entry points the header exports.
The ABI is unstable inside the 0.x line and versioned per release: pin the consumer to the exact pyscriptc release that built the archive, and rebuild both together.
