# Spike: windows-arm64 clang-backend onefile probe (2026-12-19, #2294)

## Question
Does nuitka-on-windows-11-arm accept a clang driver, and does the resulting
onefile pass the smoke matrix? (The mingw64 gcc channel is x86_64-only.)

## Method
`packaging/build.sh` routes windows-arm64 through `--clang` instead of
`--mingw64`; the release matrix gains an experimental `windows-11-arm` leg;
rehearsals are the measurement — each failure names the next piece of work.

## Measurements, in order

**Iteration 1 — the leg fails in the C backend, and the failure is upstream.**
The windows-11-arm image (`windows-11-vs2026-arm64`) carries clang after all:
`clang version 22.1.3, Target: aarch64-pc-windows-msvc` inside the VS2026
Enterprise LLVM provision (`VC\Tools\Llvm\ARM64\bin`), so no compiler
provisioning is needed. Nuitka completes the Python level, enters scons, and
dies in its own arch detection: `getCompilerArch` checks stderr for a literal
`ARM64` while clang-cl prints `Target: aarch64-pc-windows-msvc` to stdout —
the upstream code carries `# TODO: The ARM64 output for Clang is not known
yet` at exactly that line. Latest release (4.4.4) and even nuitka's develop
branch both lack the recognition: a true upstream gap, not a version lag.

**Iteration 3 — a two-line recognition patch is sufficient.**
build.sh patches the installed nuitka copy before compiling (idempotent, a
no-op once upstream fixes the line, fails loudly if the file shape changes).
With the patch the clang-cl backend compiles the onefile end to end and
**the full Windows smoke matrix passes** — rehearsal run 50520203218, leg
`build (windows-arm64, experimental)` green including `Smoke (Windows)`:
the onefile compiles and runs the compiler's own compile+run battery on
windows-11-arm.

## Verdict
windows-arm64 onefile is **yes, with a caveat**: the only blocker was
nuitka's arch detection, and the patch is small enough to carry downstream
until upstream lands the TODO. The leg stays `experimental` in the matrix —
the same posture windows-x86_64 already ships under — so it cannot gate a
release while it proves out. The x86_64 path is untouched (the change is
arch-gated) and green in the same rehearsal.

## Follow-ups
- Upstream the recognition patch to nuitka (the TODO is literally marked);
  retire the build.sh patch when a release carries it.
- When the leg has a few green rehearsals, the experimental flag is the
  owner's call, same as x86_64.
