---
name: pyscriptc
description: Check, annotate and compile Python with pyscriptc into a native binary. Use when shipping, compiling or speeding up a Python script or program, when adding type annotations so code compiles natively, when reading pyscriptc lane output (Native, Island, Blocked) or PS diagnostic codes, or when using pyscriptc coverage, verify, explain or reduce.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->

# pyscriptc for agents

pyscriptc compiles typed Python into a native program that runs without
Python installed. Parts it cannot compile yet can run on Python, as islands
inside the program. The compiler reads type annotations as its lowering
input: a missing annotation is a fence (`PS1001`), not an inferred `Any`.

This skill is the agent loop. The full rules live in the docs; read them
instead of guessing when a construct is not covered here.

## Setup

```sh
uv tool install pyscriptc
pyscriptc doctor
```

`doctor` reports the toolchain (zig or clang driver), the checker, the
pinned Python oracle and the cache. Fix what it flags before compiling.
To run from a source checkout instead of an install, `uv run pyscriptc`
from the repository root works the same way.

## The loop

1. `pyscriptc assess FILE` (add `--json` for the full report). It classifies
   every definition and import into three lanes and prints a plane map:
   - **Native**: compiled to machine code. This is where speed and the small
     binary come from.
   - **Island**: runs on Python inside the program. Same behaviour,
     interpreter speed.
   - **Blocked**: the build stops with a file, a line and a numbered code.

   Show the user the per-lane counts before changing code.
2. Annotate until `assess` reports what you need. Add annotations; do not
   change behaviour. A local first bound to a value cannot be widened later,
   so declare the optional up front (`p: Path | None = None`).
3. `pyscriptc compile FILE --emit bin -o app` writes the binary; `./app`
   runs it. For a named entry point use `--call FUNC` (and `--args '[...]'`
   for its arguments). `pyscriptc run FILE` compiles (cached) and runs in one
   step.
4. `pyscriptc verify FILE` compiles the program, runs it under Python 3.14
   and natively, and byte-compares stdout, stderr and the exit code. A
   `match` verdict is the receipt; a divergence names the side that differs.

## When a line is blocked

- `pyscriptc coverage FILE` lists every fence with `file:line:col`, the code,
   the family and a hint naming the typed idiom. The first fence is the
   cause; the rest are cascades. Fix the first, then re-run coverage.
- `pyscriptc explain CODE` describes one diagnostic code and its fix.
- `pyscriptc reduce FILE --fence CODE` delta-debugs the file to a minimal
   reproducer, written to `FILE.min.py` (`--print` prints instead).
- Code that must keep dynamic behaviour can route to the island instead of
   being rewritten: `assess` prints the exact `[tool.pyscriptc.fallback]`
   block for `pyproject.toml`, or compile with `--fallback=cpython` /
   `--island`. Say so plainly; it is a lane, not a failure.
- `pyscriptc logs` prints the audit-log path and tail; every invocation
   records a JSONL record under `~/.cache/pyscriptc/log/`.

## Typing rules that decide what lowers

- Annotate every binding before use: `counts: dict[str, int] = {}` lowers,
  `counts = {}` fences.
- Optionals are single-arm only: `T | None` lowers; `A | B` fences
  (`PS1101`), `A | B | None` fences (`PS1102`).
- `typing` and `typing_extensions` are annotation-only: importing them is
  free, but using a typing name as a value (`cast(...)`, `get_type_hints(...)`,
  `NewType(...)`) fences `PS2002`.
- `Any`, `object`, `Protocol`, `Callable` and `TypeVar` as value types fence
  (`PS1104` and friends); annotate the concrete type.
- `isinstance` takes scalar and class names only, never generics.
- Iteration shapes erase to list forms: `Iterator[int]`, `Iterable[int]`,
  `Sequence[int]`, `Generator[...]` lower from `typing` or `collections.abc`.
- PEP 695 generics (`def f[T](...)`) fence; use `T = TypeVar("T")` plus
  `def f(xs: list[T]) -> T`, which monomorphizes per call site.
- `NamedTuple` and `TypedDict` class bases fence; use
  `@dataclasses.dataclass` or a plain `dict[K, V]`.
- `Literal`, `Self`, `ParamSpec` fence; `Final`, `ClassVar`, `Annotated`
  unwrap and lower.
- Runtime introspection (`get_type_hints`, `inspect.signature`, `**kwargs`
  forwarding) is island material, not a typing failure.

The per-construct table with probed fences is the user docs page
`docs/guide/python-subset.md` (served at
https://pyscriptc.pages.dev/docs/guide/python-subset/). The agent-facing
rules are `.agents/docs/python-style.md` in the repository. Numbered runtime
differences from Python are `docs/reference/divergences.md`. Live
per-module and per-builtin support status is generated compat data, never a
markdown table: https://pyscriptc.pages.dev/compat/data/ (compat.json,
support.json, what_will_fail.json).

## Where things live

- User docs: https://pyscriptc.pages.dev/docs/ (llms export:
  https://pyscriptc.pages.dev/llms.txt, agent entry point:
  https://pyscriptc.pages.dev/agent.md)
- CLI reference: `docs/reference/cli.md` in the repository, or
  `pyscriptc --help` per subcommand.
- Compat data and the "are we native yet" page:
  https://pyscriptc.pages.dev/compat/
- Source and issues: https://github.com/sigilco/pyscriptc
