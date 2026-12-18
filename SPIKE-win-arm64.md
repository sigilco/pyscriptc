# Spike: windows-arm64 release leg (2026-12-18)

## Question
What stands between the CI-proven pip-path support on windows-11-arm and a
onefile release artifact?

## Known before the probe
- The compiler compiles+runs natively on windows-11-arm (CI lane
  `windows native compile (arm64)`, full win-parity battery, green).
- `packaging/build.sh` whitelisted only windows-x86_64; MSYS2 `uname -m` on
  arm64 reports `aarch64` — normalized to the `arm64` artifact spelling here.
- Two predicted blockers, both in the onefile pack rather than the compiler:
  1. `--mingw64`: the gcc MinGW64 toolchain Nuitka downloads is x86_64-only;
     aarch64-windows has no mingw64 gcc. Nuitka's win_arm64 support, where it
     exists, goes through MSVC or clang — neither is provisioned in the build.
  2. ~~pyrefly is bundled as a native executable from the pip wheel; a
     win_arm64 pyrefly wheel may not exist.~~ **CLEARED by direct
     evidence**: pyrefly ships `py3-none-win_arm64` wheels for the entire
     pinned range (1.4.0, 1.4.1 verified on PyPI).

## Method
Matrix leg added (experimental, same as x86_64) and a rehearsal dispatched on
this branch. The build failing fast IS the probe: each failure mode names the
next piece of work.

## Result — rehearsal measured, three concrete findings

Rehearsal run on this branch (matrix legs all executed; linux+macos green,
verify-dists green). The two windows legs failed for independent reasons:

**Finding 1 — `build.sh` arch auto-detection does not work on windows-11-arm.**
The Actions shell is Git Bash, an x86_64 binary running under emulation even
on arm64 runners, so `uname -m` reports `x86_64` — the arm64 leg built with
`--output-filename=pyscriptc-windows-x86_64.exe`. Meanwhile the actual
toolchain IS native arm64 (`Python\3.14.11\arm64`, `uv-aarch64`). Fix: detect
from `$RUNNER_ARCH` (or `python -c platform.machine()`), never uname, on
Windows. The aarch64 normalization in this branch was right but insufficient.

**Finding 2 — Nuitka 4.3 on Python 3.14: cache-miss builds are broken.**
On the first-ever arm64 build (cache empty): "Internal structure mapping for
Python 3.14 is missing. Extracting offsets dynamically via zig" then
`FATAL: Failed to generate headers dynamically: No module named
'nuitka.tools.quality'` — the dynamic-extraction path imports a module that
does not ship in the pip-installable nuitka package. x86_64 never hits this
only because its `nuitka-dl` cache is warm from prior rehearsals. This is
arch-independent and would break ANY fresh windows build — including a user's
first local build. Cheapest real fix is likely the nuitka upgrade the tool
itself nags about (4.3 → 4.4.4, which advertises newer-Python support);
alternative is priming/seeding the offset cache.

**Finding 3 — the mingw64 question is still open, but the evidence points the
predicted way.** The x86_64 build's compiler is a downloaded gcc at
`Cache\DOWNLO~1\gcc\x86_64\15.2.0posix-13.0.0-msvcrt\mingw64` — Nuitka's
download channel ships x86_64 gcc only; no aarch64-w64-mingw32 gcc exists in
that channel (or in MSYS2 proper, where arm64 means clangarm64). The
win-arm64 onefile almost certainly needs the MSVC or clang backend instead of
`--mingw64` — a different build path, with runner provisioning (clang is not
currently installed in the legs).

**Non-finding — pyrefly**: ships win_arm64 wheels for the whole pinned range;
the bundling step is not a blocker.

**Non-finding — the x86_64 smoke failure in this run** is the known
pre-existing USERPROFILE/check.py breakage the main thread is fixing in #2226;
this branch predates it. Not arm-related.

## Verdict
NOT the one-matrix-leg plumbing job the assessment hoped. Ordered work:
1. arch detection fix (small, benefits x86_64 correctness too)
2. nuitka 4.4.x upgrade probe (unblocks cache-miss builds on ALL windows
   targets — arguably a release-relevant x86_64 robustness fix regardless)
3. the real arm64 question: MSVC/clang-backend nuitka build on windows-11-arm,
   a half-day probe once 1+2 land.
