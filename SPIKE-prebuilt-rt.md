# Spike: prebuilt runtime objects (2026-12-19)

## Question
The runtime C units are fixed — can they ship prebuilt per-target instead of
being recompiled by the user's toolchain on cold cache?

## Measured (linux-x86_64, clang driver, trivial probe program)

| compile state | wall time |
|---|---|
| cold cache (fresh rtcache dir) | **5.8 s** |
| warm cache | 1.0-1.2 s |

The cold/warm delta — **~4.6s, 80% of cold compile time** — is the 68 runtime
units each getting a full clang -O2 invocation. CI matrix legs and every
first-compile pay this per target, per machine, forever.

## Object economics
- 68 units, 7.7 MB unstripped, **3.3 MB stripped** (~1 MB compressed) per target
- dominated by ps_unicode (1.6 MB — the Unicode tables), ps_rt, ps_ndarray
- portability: objects reference libc as undefined symbols resolved at link —
  portable across same-triple machines; zig-target objects are hermetic by
  construction (bundled sysroot)

## Adversarial finding: not byte-reproducible
Same-key objects compiled independently differ (~14% of bytes) — embedded
temp paths in debug/symbol sections. Irrelevant for correctness of shipped
prebuilts (they're built once and shipped, not reproduced), but it kills
content-addressed attestation as a verification story — verification must be
behavioral (the probe battery), not hash equality. Also: strip before
shipping (2.3x size win).

## What does NOT go away
The user-program `.ll -> .o` assemble and the final link still need the
driver. The toolchain dependency shrinks but survives — prebuilts remove the
68-unit -O2 wall, not clang/zig.

## Design sketch
1. Release builds (already compile every target) emit stripped objects +
   a manifest keyed by the SAME key function rtcache uses today.
2. rtcache lookup order becomes: cache dir → package prebuilt tier → compile.
   No key-function change needed if the manifest records the keys; a runtime
   source edit changes the key and falls through to compile honestly.
3. Per-platform wheels carry the host target's prebuilts only (~1 MB
   compressed) — the esbuild pattern again; cross-target prebuilts ship as
   extras or download-on-first-use.
4. Verification: the win-parity/WASI batteries run against prebuilt-tier
   compiles in CI — behavioral equivalence, no hash attestation.

## Verdict
**High ROI, zero backend politics, do it.** Cold compile 5.8s → ~1s (5.8x);
CI compile legs drop comparably; cost ~1 MB compressed per target in the
wheel. Independently valuable AND the enabler for the dev-tier backend spike
(runtime C compilation is the other thing standing between the compiler and
a clang-free fast path).
