#!/usr/bin/env bash
# Build the pyscriptc release binary with Nuitka onefile (payload cached under the user cache dir after the first run).
#
#   packaging/build.sh                 build for the host OS and arch
#   packaging/build.sh --check-env     print the detected target and tool versions, build nothing
#
# Output: packaging/dist/pyscriptc-<os>-<arch>[.exe]
#   os: macos|linux|windows, arch: arm64|aarch64|x86_64
# Run it where the target runs. Nuitka does not cross compile, so each target is built on
# its own OS and arch (linux targets inside the Linux dev container or a native Linux host).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/.." && pwd)"

uname_s="$(uname -s)"
case "$uname_s" in
  Darwin) os=macos ;;
  Linux) os=linux ;;
  MINGW*|MSYS*|CYGWIN*) os=windows ;;
  *) echo "unsupported OS: $uname_s" >&2; exit 2 ;;
esac
# Arch detection (issue #2289): on Windows the Actions shell is x86_64 Git
# Bash even on arm64 runners, so `uname -m` answers the emulator's arch while
# the toolchain builds for the host's. $RUNNER_ARCH is the runner truth in
# CI; a local Windows build falls back to the Python it will package, which
# is the arch the binary actually comes out as. uname stays authoritative on
# macOS and Linux, where shell and toolchain agree.
if [ "$os" = windows ]; then
  if [ -n "${RUNNER_ARCH:-}" ]; then
    arch="$(printf '%s' "$RUNNER_ARCH" | tr 'A-Z' 'a-z')"
  elif command -v python >/dev/null 2>&1; then
    arch="$(python -c 'import platform; print(platform.machine().lower())')"
  else
    arch="$(uname -m)"
  fi
  case "$arch" in
    x64|amd64) arch=x86_64 ;;
    arm64|aarch64) arch=arm64 ;;
  esac
else
  arch="$(uname -m)"
fi
case "$os-$arch" in
  macos-arm64|macos-x86_64|linux-aarch64|linux-x86_64|windows-x86_64|windows-arm64) ;;
  *)
    echo "unsupported target $os-$arch (documented: macos-arm64, macos-x86_64, linux-aarch64, linux-x86_64, windows-x86_64, windows-arm64)" >&2
    exit 2
    ;;
esac
# venv directory stays free of the .exe suffix so it is not confused with the artifact.
stem="pyscriptc-$os-$arch"
if [ "$os" = windows ]; then
  name="$stem.exe"
else
  name="$stem"
fi

if [ "${1:-}" = "--check-env" ]; then
  echo "target: $name"
  command -v clang >/dev/null && clang --version | head -1 || echo "clang: MISSING (needed at run time, not build time)"
  command -v uv >/dev/null && uv --version || echo "uv: MISSING"
  exit 0
fi

cd "$root"
# One venv per target under packaging/build/ so a Linux container run and a macOS run never share
# an interpreter, and the dev venv is left alone.
venv="${UV_PROJECT_ENVIRONMENT:-$here/build/venv-$stem}"
export UV_PROJECT_ENVIRONMENT="$venv"
if [ "$os" = linux ] && ! command -v patchelf >/dev/null; then
  echo "patchelf is required for Nuitka onefile on Linux (apt-get install patchelf)" >&2
  exit 2
fi
uv sync --group packaging --quiet

out="$here/dist"
work="$here/build"
mkdir -p "$out" "$work"

# pyrefly is the default preflight and is a native executable, not a Python module, so the
# onefile cannot reach it through `sys.executable -m pyrefly`. Ship it as a data file under
# bin/; entry.py points PYREFLY_BIN at the extracted copy.
pyrefly_exe="$(uv run --group packaging python -c 'import os, sysconfig; print(os.path.join(sysconfig.get_path("scripts"), "pyrefly" + (sysconfig.get_config_var("EXE") or "")))')"
[ -f "$pyrefly_exe" ] || { echo "pyrefly executable not found at $pyrefly_exe" >&2; exit 1; }
pyrefly_dest=bin/pyrefly
[ "$os" = windows ] && pyrefly_dest=bin/pyrefly.exe

# Nuitka does not understand MSYS-style paths (/d/a/...) in --include-data-files
# globs: "does not match any files". Pass native Windows paths on Windows.
nroot="$root"
nwork="$work"
if [ "$os" = windows ]; then
  nroot="$(cygpath -w "$root")"
  nwork="$(cygpath -w "$work")"
  pyrefly_exe="$(cygpath -w "$pyrefly_exe")"
fi

# Data files the compiler reads at run time: the C runtime it links beside every program.
# llvm.py globs runtime/*.c next to its own __file__, so they must sit at pyscriptc/runtime/.
# The pyrefly preflight reads the vendored typeshed (a mypy-free copy) from pyscriptc/_typeshed.
# Cache the onefile payload. The default spec extracts to a fresh temp dir on every run and
# deletes it on exit, so every start pays the full unpack. A static spec under the user cache
# dir ({CACHE_DIR} is ~/Library/Caches, ~/.cache or %LOCALAPPDATA%) unpacks once and later
# starts reuse it. The key carries the project version and the source commit so a rebuilt
# binary never reuses a stale tree.
version="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)"
rev="$(git rev-parse --short=12 HEAD 2>/dev/null || echo nogit)"
cache_spec="{CACHE_DIR}/pyscriptc/onefile-$version-$rev"
args=(
  --onefile
  "--onefile-tempdir-spec=$cache_spec"
  --assume-yes-for-downloads
  --output-dir="$nwork"
  --output-filename="$name"
  --include-package=pyscriptc
  # --include-data-dir drops .pyi files; select the stubs (and the license) explicitly.
  "--include-data-files=$nroot/src/pyscriptc/_typeshed=pyscriptc/_typeshed/=**/*.pyi"
  "--include-data-files=$nroot/src/pyscriptc/_typeshed/LICENSE=pyscriptc/_typeshed/LICENSE"
  "--include-data-files=$pyrefly_exe=$pyrefly_dest"
  "--include-data-files=$nroot/src/pyscriptc/_pyright_stubs=pyscriptc/_pyright_stubs/=**/*.pyi"
  # embed.lock_path() looks for packaging/runtime.lock.toml next to the package dir.
  "--include-data-files=$nroot/packaging/runtime.lock.toml=packaging/runtime.lock.toml"
  "--include-data-files=$nroot/src/pyscriptc/target.json=pyscriptc/target.json"
  "--include-data-files=$nroot/src/pyscriptc/native_packages.json=pyscriptc/native_packages.json"
  # The island compat facade reads these small Python veneers as text at
  # compile time. Nuitka compiles the same modules into the binary, so they
  # must additionally travel as data or the facade is empty in the release
  # binary (issue #2754).
  "--include-data-files=$nroot/src/pyscriptc/__init__.py=pyscriptc/__init__.py"
  "--include-data-files=$nroot/src/pyscriptc/_annotations.py=pyscriptc/_annotations.py"
  "--include-data-files=$nroot/src/pyscriptc/_runtime_model.py=pyscriptc/_runtime_model.py"
  "--include-data-files=$nroot/src/pyscriptc/_runtime_db.py=pyscriptc/_runtime_db.py"
  "--include-data-files=$nroot/src/pyscriptc/runtime/*.c=pyscriptc/runtime/"
  "--include-data-files=$nroot/src/pyscriptc/runtime/*.h=pyscriptc/runtime/"
  # The zig runtime units (ps_*.zig) compile beside every program exactly like
  # the C units - the distribution must carry them or every link misses the
  # zig-object symbols (ps_alloc, ps_seq_new, ps_raise_code - the rehearsal
  # smoke failure).
  "--include-data-files=$nroot/src/pyscriptc/runtime/*.zig=pyscriptc/runtime/"
  # rt_wasm.c joins wasm-target compiles from the runtime/wasm subdirectory;
  # the top-level glob does not reach it.
  "--include-data-files=$nroot/src/pyscriptc/runtime/wasm/*.c=pyscriptc/runtime/wasm/"
  # ps_hash.c includes the owned hash family by relative path; the compiler
  # binary must carry those inputs beside the runtime or every release smoke
  # fails assembling the program (issue #2559).
  "--include-data-files=$nroot/src/pyscriptc/vendor/pyscriptc-hashes/include/*.h=pyscriptc/vendor/pyscriptc-hashes/include/"
  "--include-data-files=$nroot/src/pyscriptc/vendor/pyscriptc-hashes/src/*.c=pyscriptc/vendor/pyscriptc-hashes/src/"
  # The third-party license texts a bundle output stages (issue #709).
  "--include-data-files=$nroot/src/pyscriptc/pbs_licenses=pyscriptc/pbs_licenses/=**/*"
  --nofollow-import-to=pytest
  --nofollow-import-to=mypy
  --nofollow-import-to=tkinter
  --python-flag=no_docstrings
  --remove-output
)
# Small hosts (the 2 GB dev container) can run out of memory compiling lower.py.
if [ "${NUITKA_LOW_MEMORY:-0}" = 1 ]; then args+=(--low-memory); fi
if [ -n "${NUITKA_JOBS:-}" ]; then args+=("--jobs=$NUITKA_JOBS"); fi
if [ "$os" = macos ]; then
  args+=(--macos-target-arch="$arch")
fi
if [ "$os" = windows ]; then
  if [ "$arch" = arm64 ]; then
    # No aarch64-w64-mingw32 gcc exists in Nuitka's download channel or in
    # MSYS2 proper (arm64 there means clangarm64): the arm64 onefile goes
    # through the clang backend. Probe of issue #2294 — whether the runner
    # image's LLVM provision accepts this is exactly what the rehearsal
    # measures.
    args+=(--clang)
    # Measured rehearsal finding: nuitka 4.4.4 (latest) cannot detect the
    # arch of the VS clang-cl its --clang selects on arm64 — getCompilerArch
    # checks stderr for a literal "ARM64" while clang-cl prints
    # "Target: aarch64-pc-windows-msvc" to stdout, and upstream marks the
    # case TODO even on develop. The probe patches the two-line recognition
    # into the installed copy; when upstream fixes it the patch is a no-op
    # (the needle no longer matches) and can retire.
    uv run --group packaging python - <<'PYEOF'
from pathlib import Path
import nuitka, sys
target = Path(nuitka.__file__).parent / "build" / "SconsUtils.py"
src = target.read_text(encoding="utf-8")
needle = 'elif b"ARM64" in process_result.stderr:'
if needle in src and b"aarch64" not in src.encode():
    src = src.replace(needle, needle[:-1] + ' or b"aarch64" in process_result.stdout:', 1)
    target.write_text(src, encoding="utf-8")
    print(f"patched {target}")
elif b"aarch64" in src.encode():
    print("nuitka already recognises aarch64 clang; the patch can retire", file=sys.stderr)
else:
    print("FATAL: nuitka SconsUtils.py shape changed; re-measure the probe", file=sys.stderr)
    sys.exit(1)
PYEOF
  else
    # Experimental artifact. Nuitka on Python 3.13+ rejects MinGW64 unless this
    # switch is set. --assume-yes-for-downloads (above) fetches that toolchain.
    # Emitted programs still need POSIX headers and are out of scope.
    args+=(--mingw64 --experimental=force-mingw64)
  fi
fi

PYTHONPATH="$root/src${PYTHONPATH:+:$PYTHONPATH}" \
  uv run --group packaging python -m nuitka "${args[@]}" "$here/entry.py"

mv -f "$work/$name" "$out/$name"
chmod +x "$out/$name"
echo "built $out/$name ($(du -h "$out/$name" | cut -f1))"
