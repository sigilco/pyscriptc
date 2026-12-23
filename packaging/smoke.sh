#!/usr/bin/env bash
# Release smoke test: run the built binary, compile a program, run it, compare with CPython 3.12.
#
#   packaging/smoke.sh [BINARY] [SOURCE.py] [FUNCTION] [ARGS_LITERAL]
#
# Defaults: BINARY=packaging/dist/pyscriptc-<os>-<arch>, SOURCE=packaging/smoke/hello.py (a fixed
# fixture that defines hello(n); examples/hello.py is a first-run demo and may change),
# FUNCTION=hello, ARGS=[20].
# The binary is copied to an empty temp directory and run from there, so nothing from the source
# tree (no src/, no venv) can leak into the result. Needs clang on PATH and `uv` (for CPython 3.12).
# Exit 0 on a match, 1 on any mismatch or failure.
# Windows (git bash): default binary packaging/dist/pyscriptc-windows-x86_64.exe.
# Full compile+run smoke, same as unix: the runtime's POSIX surface is ported
# (ps_mix.c loads through LoadLibrary, io is CRT binary mode — #1667) and the
# zig driver targets x86_64-windows-gnu natively (#1681). zig.exe must be on
# PATH — the release workflow installs the ziglang wheel and prepends its
# directory.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
uname_s="$(uname -s)"
case "$uname_s" in
  Darwin) os=macos ;;
  Linux) os=linux ;;
  MINGW*|MSYS*|CYGWIN*) os=windows ;;
  *) os=unknown ;;
esac
arch="$(uname -m)"
if [ "$os" = windows ]; then
  bin="${1:-$here/dist/pyscriptc-windows-x86_64.exe}"
else
  bin="${1:-$here/dist/pyscriptc-$os-$arch}"
fi
src="${2:-$here/smoke/hello.py}"
func="${3:-hello}"
fargs="${4:-[20]}"

fail() { echo "SMOKE FAIL: $*" >&2; exit 1; }
[ -f "$bin" ] || fail "binary not found: $bin"
pyscriptc_name=pyscriptc
prog_out=prog.bin
if [ "$os" = windows ]; then
  pyscriptc_name=pyscriptc.exe
  prog_out=prog.exe
fi
if [ "$os" != windows ]; then
  [ -x "$bin" ] || fail "binary not found or not executable: $bin"
  command -v clang >/dev/null || fail "clang is not on PATH (see packaging/TOOLCHAIN.md)"
  # zig is a hard requirement on unix since #2416: the runtime carries zig
  # units whatever the driver, so a missing zig fails every compile (PS0001).
  command -v zig >/dev/null || fail "zig is not on PATH (the ziglang wheel supplies it - see packaging/TOOLCHAIN.md)"
else
  command -v zig >/dev/null || fail "zig is not on PATH (the ziglang wheel supplies it — see packaging/TOOLCHAIN.md)"
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir "$work/run" "$work/ref"
cp "$bin" "$work/run/$pyscriptc_name"
cp "$src" "$work/run/prog.py"
cp "$src" "$work/ref/prog.py"

# The clean environment spells home per platform: HOME everywhere, plus
# USERPROFILE on windows - the Win32 home lookup the CRT and pathlib both
# use, which never consults HOME.
# The environment the binary runs in. On unix HOME is the whole home contract.
# On windows the binary is a native program inside an MSYS shell: every path it
# reads must be the WINDOWS spelling, because the CRT, the onefile bootstrapper
# and pathlib all resolve drive-relative garbage out of MSYS spellings like
# /tmp. rehearsal rounds two and three pinned this: USERPROFILE as /tmp/tmp.x
# broke extraction silently, TEMP=/tmp kept it silent after USERPROFILE was
# fixed. Everything windows-side therefore spells cygpath -w, and the spellings
# point INSIDE the work directory so the clean environment stays hermetic.
homeenv=(HOME="$work")
binpath="$PATH"
if [ "$os" = windows ]; then
  wwork="$(cygpath -w "$work")"
  # The onefile bootstrapper extracts under %USERPROFILE%\AppData\Local and
  # does not create the intermediate AppData\Local: against a fresh hermetic
  # home the mkdir fails with ERROR_PATH_NOT_FOUND and the binary exits 3
  # silently, before Python ever runs. Pre-create it so the hermetic home
  # has the shape of a real windows profile.
  mkdir -p "$work/AppData/Local"
  homeenv+=(
    USERPROFILE="$wwork"
    TEMP="$wwork"
    TMP="$wwork"
    LOCALAPPDATA="$wwork"
  )
  [ -n "${SYSTEMROOT:-}" ] && homeenv+=(SYSTEMROOT="$SYSTEMROOT")
  # PATH converts wholesale: the compiler subprocess-spawns zig and the
  # driver through the native Windows PATH lookup, which reads nothing out
  # of MSYS spellings like /c/hostedtoolcache. cygpath -p -w maps each entry.
  binpath="$(cygpath -pw "$PATH")"
fi

# 1. the binary starts and answers without a Python install. The output is
# captured, not dropped: a silent failure here is undiagnosable otherwise
# (the first windows rehearsal round-trip proved it).
if ! (cd "$work/run" && env -i PATH="$binpath" "${homeenv[@]}" ./$pyscriptc_name explain PS2002 >"$work/explain.out" 2>"$work/explain.err"); then
  echo "--- explain stdout ---" >&2
  cat "$work/explain.out" >&2
  echo "--- explain stderr ---" >&2
  cat "$work/explain.err" >&2
  if [ "$os" = windows ]; then
    # The windows leg iterates blind through CI, one environment hypothesis
    # per 40-minute rehearsal round-trip. On failure, probe every plausible
    # environment shape in ONE run and report the exit codes and output
    # heads: which shape (if any) the binary actually starts under answers
    # in a single rehearsal what a guess-per-round answers in five.
    probe() {
      local label="$1"; shift
      local rc=0
      : >"$work/probe.out"; : >"$work/probe.err"
      (cd "$work/run" && "$@" >"$work/probe.out" 2>"$work/probe.err") || rc=$?
      echo "--- probe $label: rc=$rc" >&2
      sed 's/^/  out: /' "$work/probe.out" | head -4 >&2
      sed 's/^/  err: /' "$work/probe.err" | head -4 >&2
    }
    echo "=== windows environment probe matrix ===" >&2
    probe inherited ./$pyscriptc_name explain PS2002
    probe msys-minimal env -i PATH="$PATH" HOME="$work" ./$pyscriptc_name explain PS2002
    probe msys-path-win-home env -i PATH="$PATH" "${homeenv[@]}" ./$pyscriptc_name explain PS2002
    probe win-path-win-home env -i PATH="$binpath" "${homeenv[@]}" ./$pyscriptc_name explain PS2002
    probe no-path-win-home env -i "${homeenv[@]}" ./$pyscriptc_name explain PS2002
    probe bare env -i ./$pyscriptc_name explain PS2002
  fi
  fail "binary did not start (explain PS2002 failed)"
fi

# 2. compile and run, preflight on. The -o target must be absolute: cli.py runs the
# built program with `subprocess.run([str(binary)])`, and a bare name with no path
# separator is resolved through PATH, never through the cwd.
got="$(cd "$work/run" && env -i PATH="$binpath" "${homeenv[@]}" ./$pyscriptc_name compile prog.py --run --call "$func" --args "$fargs" -o "$work/run/$prog_out" 2>"$work/stderr.txt")" \
  || { cat "$work/stderr.txt" >&2; fail "compile or run failed (exit $?)"; }
if [ -z "$got" ]; then
  echo "--- stderr from compile --run (empty stdout) ---" >&2
  cat "$work/stderr.txt" >&2
  ls -la "$work/run" >&2
  echo "--- rerun with --debug=all ---" >&2
  rc=0
  (cd "$work/run" && env -i PATH="$binpath" "${homeenv[@]}" ./$pyscriptc_name compile prog.py --run --call "$func" --args "$fargs" -o "$work/run/$prog_out" --debug=all) >&2 || rc=$?
  echo "exit code: $rc" >&2
fi

# 3. the same function under CPython 3.14
want="$(cd "$work/ref" && uv run --no-project --python 3.14 python -I -c '
import ast, importlib.util, sys
spec = importlib.util.spec_from_file_location("prog", "prog.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(getattr(mod, sys.argv[1])(*ast.literal_eval(sys.argv[2])))
' "$func" "$fargs")" || fail "CPython 3.14 reference run failed"

echo "binary : $got"
echo "cpython: $want"
[ "$got" = "$want" ] || fail "stdout differs"
echo "SMOKE OK ($(basename "$bin"), $(basename "$src"))"
