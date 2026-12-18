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

## Result
(pyrefly blocker cleared pre-flight, see above. The mingw64 question is
what the running rehearsal answers — updated when it lands.)
