---
title: Distribution shapes and sizes
description: What a compiled program costs to ship in each embed mode, measured, and how the island tax amortizes across a multi-binary distribution.
---

# Distribution shapes and sizes

A compiled program ships in one of four shapes, picked by `--embed-python` and `--onefile` at compile time.
The shape decides what the artifact carries, what the target host must provide, and what the distribution costs in bytes.

The numbers below are measured on Linux x86_64 for a hello-world program, once fully native and once forced onto the island plane (an `eval` call).
They are sizes of one specific probe, not guarantees; a real program adds its own native code and data on top, while the island side of the table stays nearly constant because libpython dominates it.

## The measured matrix

| shape | artifact | uncompressed | compressed (tar.gz) | host requirement |
|---|---|---|---|---|
| fully native | one file | 4.9 MB | about 2 MB | nothing |
| island, `host` embed | one file | 4.9 MB | about 2 MB | a compatible libpython on the host |
| island, `bundle` embed | a tree (`bin/`, `lib/`, `share/`) | 41 MB apparent | 17.1 MB | nothing |
| bundle + `--strip-runtime` | a tree | 29 MB apparent | 14.4 MB | nothing |
| bundle + `--embed-stdlib minimal` | a tree | 41 MB apparent | 16.4 MB | nothing |
| bundle + `--onefile` | one file | 17.0 MB | already compressed | nothing |

The measured `host` row is the Linux shape. On Windows a `host` compile also copies the exact `pythonXY.dll` and `python3.dll` beside the executable, because static DLL imports resolve before the program can repair the loader search path; those side-by-side DLLs make the linked interpreter deterministic but do not carry the stdlib or installed packages, so the output is still a host embed rather than a bundle.

Three facts the table surfaces:

- The island tax is libpython, not the program. The bundled `libpython3.14.so` is 33 MB of the 41 MB tree; the byte-compiled stdlib zip is 4.5 MB, and trimming it to the minimal closure saves under 1 MB compressed. Program size is noise next to the runtime.
- `--strip-runtime` is the single biggest saving: it strips debug and static symbols from the staged libpython and takes the compressed distribution from 17.1 MB to 14.4 MB. Ship it unless you debug the interpreter itself.
- `--onefile` repacks the same tree into one executable whose payload is already compressed, so a distribution archive gains nothing further. One file is the right shape when the install step is "copy this binary"; the tree shape is the right one when a package manager lays out `bin/`, `lib/` and `share/` itself.

## The multiplicative island tax

Every binary that falls to the island plane embeds its own CPython.
A distribution split into N cooperating native binaries pays the tax N times: thirty small workers that would be single-digit megabytes fully native become fifteen times that as soon as each needs one islanded import.

The amortization levers, in the order to reach for them:

1. **Shrink the island surface first.** The tax is per-binary-per-island, so the cheapest megabyte is the one never embedded: annotate the hot import so it compiles natively, or adopt a dependency with a compile-native lane. The compile audit (`compile-audit/1` in the report) names exactly what keeps each binary on the island plane.
2. **One island binary, many native ones.** When a decomposition has one genuinely dynamic component, give it its own entry point and keep the workers native. The island tax is paid once, by the binary that needs it.
3. **`host` embed when the host is yours.** On managed fleets (containers, controlled images) the host shape moves the runtime cost out of every artifact into one base image layer, shared by every binary and every version. The artifact is then indistinguishable in size from a native one. The trade is real: the host must provide a compatible libpython, so this is a fleet shape, never a public-download shape.
4. **Shared extraction is not implemented.** There is no mechanism today for several bundle binaries on one host to share one extracted runtime; each carries its own. If a distribution genuinely needs N island binaries on uncontrolled hosts, the honest answer today is the onefile shape per binary and acceptance of the tax, or a single fat binary instead of N small ones. Tracked as [issue #1797](https://github.com/sigilco/pyscriptc/issues/1797).

## What the target host must provide

| shape | runtime dependency |
|---|---|
| fully native | the platform libc it links; no Python anywhere |
| island `host` | the libpython it linked, at the version the compiler used |
| island `bundle` / onefile | nothing; the runtime travels inside |

The bundle and onefile shapes are the zero-dependency distributions: the artifact runs on a bare host of the right platform, which is the point of the compiler for most users.
The licenses of everything inside the bundle travel with it under `share/licenses/`; see [Runtime pack and licenses](runtime-pack.md).

## Choosing a shape

- Public CLI download, single artifact: bundle `--onefile --strip-runtime`.
- Package-manager or image layout with `bin/`/`lib/` trees: bundle tree with `--strip-runtime`.
- Internal fleet with a controlled base image: `host` embed, smallest artifacts, runtime amortized into the image.
- Program compiles fully native: none of this applies; the artifact is one small file either way.
