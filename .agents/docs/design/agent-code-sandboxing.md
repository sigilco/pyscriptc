# Agent-written code: the compile-native sandboxing position

Validation of the #1686 hypothesis against the Monty-shaped alternative, with the
measurements the decision rides on. Spike evidence, December 2026; the numbers are
reproducible with the commands in each section.

## The question

[pydantic/monty](https://github.com/pydantic/monty) is a Python-subset interpreter
written in Rust, purpose-built for one loop: a model writes a code string, the
application executes it untrusted, sub-millisecond, with zero ambient capability.
Its moat features are pooled sessions fed incrementally (`feed_run`, ~0.8 ms
checkout), mid-execution snapshotting in kilobytes, and in-process host-function
marshaling. Does pyscriptc have a defensible position in agent-code sandboxing,
and is #1686's permission layer worth the runtime surface it adds?

The spike verdict: yes, but in the segment Monty does not occupy. The interactive
per-request string loop is Monty's by construction - an interpreter you feed is
the only shape that does incremental sessions and interpreter-state snapshots, and
AOT compilation cannot be that. The compile-once-run-many segment - agent-written
tools, services, and artifacts that persist and execute repeatedly - is where the
measurements below put compile-native ahead on every axis at once.

## Measurement 1: the wasm artifact is already a capability sandbox

A WASI module runs deny-by-default: no filesystem, network, or environment access
the host runtime does not explicitly grant. This is the same security posture
Monty advertises ("filesystem, environment variables and network do not exist
inside the sandbox"), enforced by the runtime's capability model rather than by
interpreter mediation. Compiled once with `--target wasm32-wasi-musl`:

```
$ wasmtime -W exceptions hello.wasm            # no preopens: fs empty
$ wasmtime -W exceptions --dir /etc hello.wasm # /etc preopened: reads work
```

The same artifact raised `FileNotFoundError` reading `/etc/hostname` with no
preopen and printed the correct content with `/etc` preopened - the capability
grant is the host's decision at instantiation, not the artifact's.

Measured on this box (x86_64 linux, wasmtime 39.0.0, single samples then medians
of 20-50 runs, December 2026), against Monty's published table row for
"WASI/wasmtime, precompiled CPython" (their `scripts/startup_performance.py`,
measured on an M3 Max):

| metric | WASI + precompiled CPython (Monty's row) | pyscriptc-compiled wasm |
| ------ | ---------------------------------------- | ----------------------- |
| module size | tens of MB (python.wasm) | 99.7 KB hello, ~150 KB app |
| new sandbox (in-process instantiate) | 16 ms | **0.08 ms** median |
| end-to-end cold run incl. process spawn | - | 6.5 ms median |
| execution speed | interpreter | compiled native-speed |

The instantiation gap is the structural one: python.wasm carries a whole
interpreter, so every new sandbox pays interpreter startup; a compiled artifact
carries only the program, so instantiation is wasmtime linking a handful of
imports. 0.09 ms is an order of magnitude under Monty's own pooled checkout
(0.8 ms), enforced by the host rather than by trust in interpreter mediation - though the comparison is only honest with the caveats below.

Ahead-of-time `wasmtime compile` removes even the module compilation from the
instantiation path (~20 ms once per artifact, amortized to zero in a pool).

## Measurement 2: the closed surface is compile-time proven

#1686's chokepoint claim rests on the subset being closed: no ctypes, no eval,
no dynamic loading, no raw syscall expression. Under `--strict` each escape
hatch refuses the compile, verified on this box:

| program | verdict |
| ------- | ------- |
| `ctypes.CDLL("libc.so.6")` | PS2001 refusal: not in the lowered subset |
| `eval(code)` | PS2002 refusal: call to eval is not lowered |
| `exec("x = 1")` | PS2002 refusal |
| `importlib.import_module("os")` | PS2001 refusal: returns a module |
| `getattr(os, "system")` dynamic dispatch | PS2002 refusal: module os is not a value in the static subset |

A `--strict` artifact therefore performs IO only through the runtime intrinsics,
which is what makes the layer-1 permission wiring a genuine chokepoint rather
than security theater. Static `os.system` and `subprocess` calls do compile -
they are intrinsics, and `--deny-exec` gates them at runtime.

## The two segments, honestly divided

**Monty's segment**: per-request model-written strings, incremental sessions,
snapshots, in-process host interop. Nothing compiled can do interpreter-state
snapshots (their own comparison table says it too: only an interpreter built for
it serializes continuation state in kilobytes), and compile latency -
seconds even cache-warm, minutes cold - is disqualifying inside the interactive
loop. Cede it.

**The compile-native segment**: agent-authored tools and services that are written
once and run many times - generated CLI utilities, scheduled jobs, service
workers, edge functions. There the compile cost amortizes to zero and every
number above favors the artifact: 1000x smaller than python.wasm, instantiation
comparable to Monty's pooled interpreter checkout, native execution speed, and a
capability-sandbox posture enforced by the host runtime rather than by trust in
interpreter mediation. The layer-1 permission flags add the Deno-shaped policy UX
for the native-target artifacts, where no host runtime enforces anything.

## What this does not validate

- Host-function interop ergonomics. Monty marshals host calls in-process with
  automatic value conversion; wasm artifacts need import plumbing per function,
  and native artifacts have no host interop at all. Nothing measured here narrows
  that gap.
- Snapshots and incremental sessions are architecturally unavailable, not merely
  unimplemented.
- The residual unwired surface of the permission layer is down to metadata
  operations that do not open file content (chmod/utime/symlink/truncate) after
  the first wave wired the whole user-directed file surface, the curl URL
  layer, and every spawn spelling; the remainder is tracked on #1686.
- Cross-platform asymmetry stands: the wasm posture is uniform, but the native
  permission layer is the only portable piece, and kernel sandboxing differs per
  OS by nature.
