---
title: The native driver (experimental)
description: Running the compiler as a self-compiled binary instead of an interpreted one - how to opt in, what it costs, and why it is not yet faster.
---

# The native driver (experimental)

pyscriptc can compile itself, and the self-compile receipt in CI proves the result produces byte-identical artifacts.
With `PYSC_NATIVE_DRIVER=1` set, the `pyscriptc` command re-execs into a self-compiled copy of the compiler cached under `~/.cache/pyscriptc/driver/`, keyed on the compiler version, the interpreter minor version, and the platform.
The first invocation builds the driver in the background (about a minute of CPU); every later invocation uses it.
A failed build writes a sentinel and is not retried; deleting the cache directory resets everything.

## It is not faster today

Measured on warm caches across small-to-large programs, the native driver compiles at parity with the interpreted driver (0.93x to 1.0x wall time), and slightly slower on allocation-heavy phases.
The reason is structural: for typical programs the compile is dominated by backend subprocess work (zig cc, the module verifier, the linker), which is identical in both drivers, while the frontend work the native driver accelerates is already a small share.
Where the frontend does dominate - very large programs - the reference-counting discipline the 0.13.x memory rearchitecture introduced costs the compiler's own allocation-heavy workload more than native execution saves.
The ownership optimizations on the memory roadmap (cursor inference, precise drops) are designed to close exactly that gap; when they land, this driver is the mechanism that delivers them to compile times.

The correct mental model: the driver cache today is proven distribution machinery waiting for its performance case, not a speedup.
It is opt-in and will stay opt-in until the measurements invert.

## What the driver requires

The cached binary links the host's libpython at the interpreter minor it was built against, because the compiler's fallback machinery embeds the interpreter.
A python minor upgrade changes the cache key and rebuilds; a patch upgrade keeps the soname and the binary keeps loading.
If the binary cannot start, the re-exec silently falls back to the interpreted driver, which is correct either way.

## Environment variables

| variable | effect |
|---|---|
| `PYSC_NATIVE_DRIVER=1` | opt in to the native driver re-exec |
| `PYSC_DRIVER_CACHE_DIR` | override the driver cache location |
| `PYSC_DRIVER_SELF` | internal guard set in the re-exec'd process; never set it yourself |
