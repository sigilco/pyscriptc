---
title: Debugging compiled programs
description: What to do when the compiled binary's behavior differs from CPython's — the forensic workflow, in order.
---

# Debugging compiled programs

A correct compile is byte-identical to CPython: same stdout, same behavior.
When the binary disagrees with the interpreter, that is a compiler bug, never something your code caused — and the toolkit's job is to get you from "the output is wrong" to a report that pins it.
This page is the workflow in order; each step either finds the problem or produces the artifact the next step needs.

## Step 1: confirm it is a divergence

Run the same file with CPython and with the compiled binary and compare:

```sh
python3 app.py > expected.txt
pyscriptc compile app.py --emit bin -o app
./app > actual.txt
diff expected.txt actual.txt
```

No diff means the misbehavior is in the source, not the compiler — debug it as a Python program.
A diff, a crash, a hang or a missing line is a divergence: keep reading.

## Step 2: async misbehavior — run the binary with PS_DEBUG_RT

If the program uses asyncio and the wrongness is ordering-shaped — missing lines, duplicated lines, values that depend on timing — rerun the same binary with the runtime invariant layer on:

```sh
PS_DEBUG_RT=1 ./app
```

The layer is always compiled in and activates at runtime; there is nothing to recompile.
It watches the event loop's own contract, and a violation aborts at the moment the contract breaks — before the corruption spreads — with a message that names the invariant and the frame:

```text
[ps-rt] INVARIANT VIOLATED: a poll reported COMPLETE but the frame's state is not terminal ... (frame=0x...)
[ps-rt] the async runtime broke its own contract; this is a pyscriptc bug — please report it with `pyscriptc reduce` output attached
```

A clean run under `PS_DEBUG_RT=1` is itself evidence: the loop honored its invariants, so the wrongness is elsewhere (your own logic, or a lowering bug outside the loop).
An abort means you have caught a runtime bug at its exact transition — the best possible starting point for a report.

For a timer-only asyncio reproducer, the binary also has an opt-in deterministic test clock:

```sh
PYSC_ASYNC_VIRTUAL_CLOCK=1 ./app
```

The clock starts at zero and jumps straight to the next timer only when no ready task remains.
Task ordering, cancellation delivery and timer tie-breaking stay deterministic, while a test no longer waits out the real delay.
This is not a semantic compatibility mode: it is a test harness for reproducing interleavings. `asyncio.timeout_at` reads its deadline on the virtual timeline, and event sources whose completion is external to the loop (`asyncio.to_thread`, subprocesses and file-descriptor waits) raise `RuntimeError` in this mode rather than mixing real and virtual time.

Reverse-bridge rows join the same deterministic schedule. In this mode a worker's `call_soon_threadsafe` or `run_coroutine_threadsafe` submission returns after the loop thread has processed the injected row, so one scripted worker can order callback input against virtual timer advancement; coroutine completion remains visible through the returned future. Virtual time advances only when the ready queue and injected queue are empty and no awake worker can still inject a row; a worker blocked on a still-pending reverse-bridge future counts as quiescent until the loop completes or cancels that future.
Several independent producers can still interleave their submissions in real time before the lockstep acknowledgment, so deterministic tests need one scripted worker or explicit synchronization between workers.

The switch is process-wide, so use it for one test binary invocation rather than as a library-wide default.

## Step 3: shrink the reproducer with pyscriptc reduce

`pyscriptc reduce` delta-debugs your source against a failure you choose: it deletes code that is not needed to reproduce the problem and hands back the smallest program that still fails.

```sh
pyscriptc reduce app.py --fence PS2001   # smallest source that still fences with this code
pyscriptc reduce app.py --crash          # smallest source whose compile still errors out
pyscriptc reduce app.py --predicate ./check.sh   # smallest source that still reproduces your own test
```

For a runtime divergence, write the predicate yourself: a small shell script that compiles the candidate (its path arrives in `$PSC_SOURCE`), runs it against the CPython oracle and exits 0 while they still differ — the reducer keeps whatever exits 0.
`PS_DEBUG_RT=1` belongs in that predicate for async bugs — the abort is a sharper signal than the wrong output, so the reducer converges on a smaller result.

## Step 4: collect the compile-time artifacts

When the wrongness is in what the compiler emitted, `--debug-dir` keeps every intermediate a report needs — and it writes them even when the compile fails:

```sh
pyscriptc compile app.py --emit bin -o app --debug-dir dbg
```

`dbg/` holds the lowered IR (`ir.json`), the LLVM text (`out.ll`), the exact compiler invocation (`cc.sh`) and the stage summary (`summary.json`).
The IR and the LLVM text both pass structural verification before the backend runs; a verification failure names the invariant it checked.

## Step 5: memory-level wrongness — the sanitizers

If the binary segfaults or corrupts memory, rebuild with the sanitizers:

```sh
pyscriptc compile app.py --emit bin -o app --sanitize address,undefined
./app
```

The runtime and the emitted code both build under the sanitizer, so the report points at the exact frame or field access that broke.

## Memory growth: the heap census

If the binary keeps growing but its output is otherwise correct, rerun it with the heap census armed:

```sh
PS_HEAP_CENSUS=1 ./app
```

At process exit the runtime prints live small-object counts and bytes by internal layout id to stderr, with blocks it cannot attribute tallied separately.
The census is a debugging surface: it is silent unless armed, single-threaded exits are exact, and multi-threaded exits can miss objects still held on another thread's local free list.
Allocations over the small-object pool's 512 byte ceiling are outside the census.

## Reporting

Attach three things and the report is actionable on arrival:

1. The reduced source from step 3 (or the original if reduction failed).
2. The oracle-vs-binary output pair, or the `PS_DEBUG_RT=1` violation line.
3. The `--debug-dir` artifacts when the compile itself is the suspect.

## What the compiler knows at compile time

Not every divergence is a bug.
The subset refuses some constructs at compile time with a `PSxxxx` diagnostic that names the exact line and the reason — those are documented in [Diagnostics](diagnostics.md) — and a small number of behaviors differ from CPython deliberately, each one pinned in the [divergence ledger](divergences.md).
Everything else — every behavior not fenced and not ledgered — is supposed to be byte-identical, and a difference is a bug by definition.
