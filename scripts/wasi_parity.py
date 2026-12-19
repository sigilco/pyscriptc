# SPDX-License-Identifier: Apache-2.0
"""WASI parity battery: compile the win-parity probe corpus for
wasm32-wasi-musl and execute under wasmtime, byte-comparing stdout and exit
codes against the same pinned CPython oracle the windows battery uses.

The probe artifact is platform-independent, so one compile measures the
write-once claim directly: the same .wasm runs under wasmtime on linux,
windows and macos, and every run must match the oracle bytes. Compile
failures, run failures and diffs are reported per probe rather than skipped,
because the classification IS the parity data: which of the language surface
the wasm target carries byte-exactly, and where the boundary sits.

Usage:
  python scripts/wasi_parity.py              build, run under wasmtime, compare
  python scripts/wasi_parity.py build DIR    compile probes and record oracle outputs
  python scripts/wasi_parity.py run DIR      execute the .wasm artifacts and compare

wasmtime >= v50 must be on PATH (or WASMTIME env var). The runtime needs the
exceptions proposal the emitted modules use; older runtimes fail with
"exceptions" import errors, which is a runtime-version fact, not a parity diff.
"""

import concurrent.futures as cf
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("WASI_PARITY_OUT", "/tmp/wasiparity"))
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

sys.path.insert(0, str(ROOT / "scripts"))
from win_parity import CASES, norm, record_oracle  # noqa: E402


def wasmtime() -> str:
    exe = os.environ.get("WASMTIME") or shutil.which("wasmtime")
    if exe is None:
        print("wasmtime not on PATH (set WASMTIME); need >= v50", file=sys.stderr)
        sys.exit(2)
    return exe


def compile_probe(name: str, source: str, workdir: Path) -> tuple[str, str]:
    """Compile one probe for wasm32-wasi-musl; return (status, detail)."""
    workdir.mkdir(parents=True, exist_ok=True)
    src = workdir / f"probe_{name}.py"
    src.write_text(source, encoding="utf-8")
    wasm = workdir / f"{name}.wasm"
    comp = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "-m",
            "pyscriptc",
            "compile",
            str(src),
            "--emit",
            "bin",
            "--target",
            "wasm32-wasi-musl",
            "-o",
            str(wasm),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        timeout=300,
    )
    if comp.returncode != 0:
        return ("COMPILE-FAIL", comp.stderr.decode("utf-8", "replace")[:150])
    if not wasm.exists():
        return ("COMPILE-FAIL", "no wasm artifact written")
    return ("BUILT", "")


def run_case(case_dir: Path) -> tuple[str, str, str]:
    name = case_dir.name
    wasm = case_dir / f"{name}.wasm"
    if not wasm.exists():
        return (name, "MISSING", "no wasm in the artifact")
    # --dir . preopens the case directory as the cwd: fileio probes write
    # inside their own sandbox and nowhere else. argv0 is the module name,
    # matching how wasmtime spells it.
    run = subprocess.run(
        [wasmtime(), "run", "--dir", ".", str(wasm.resolve())],
        capture_output=True,
        timeout=120,
        cwd=case_dir,
        env=ENV,
    )
    want_out = (case_dir / "oracle.stdout").read_bytes()
    want_rc = int((case_dir / "oracle.rc").read_text(encoding="utf-8"))
    ok = (norm(run.stdout), run.returncode) == (norm(want_out), want_rc)
    detail = ""
    if not ok:
        detail = (
            f"got {norm(run.stdout)[:100]!r} want {norm(want_out)[:100]!r} "
            f"rc {run.returncode}/{want_rc} err {run.stderr[:80]!r}"
        )
    return (name, "OK" if ok else "DIFF", detail)


def one(case: tuple[str, str]) -> tuple[str, str, str]:
    name, source = case
    workdir = OUT / name
    status, detail = compile_probe(name, source, workdir)
    if status != "BUILT":
        return (name, status, detail)
    record_oracle(name, source, workdir)
    return run_case(workdir)


def build_all(out: Path) -> int:
    def build_one(case: tuple[str, str]) -> tuple[str, str, str]:
        name, source = case
        status, detail = compile_probe(name, source, out / name)
        if status == "BUILT":
            record_oracle(name, source, out / name)
        return (name, status, detail)

    with cf.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(build_one, CASES))
    oks = sum(1 for r in results if r[1] == "BUILT")
    print(f"BUILD: {oks}/{len(results)}")
    for name, note, detail in results:
        print(f"{note:12s} {name} {detail[:170]}")
    return 0 if oks == len(results) else 1


def run_all(out: Path) -> int:
    case_dirs = sorted(d for d in out.iterdir() if d.is_dir())
    results = [run_case(d) for d in case_dirs]
    oks = sum(1 for r in results if r[1] == "OK")
    print(f"WASI-PARITY: {oks}/{len(results)}")
    for name, note, detail in results:
        print(f"{note:12s} {name} {detail[:170]}")
    return 0 if oks == len(results) else 1


# The expectation ratchet: what each probe is known to do today. threads
# fences at compile time because WASI preview1 has no pthreads - an honest
# boundary, not a diff. A case PASSES when reality matches the expectation,
# either way: a regression flips OK into a failure, and a fix that un-fences
# threads fails the gate until the expectation updates - the ratchet only
# moves deliberately.
EXPECT: dict[str, str] = {
    "threads": "COMPILE-FAIL",
}


def verdict(results: list[tuple[str, str, str]]) -> tuple[int, list[tuple[str, str, str, str]]]:
    rows: list[tuple[str, str, str, str]] = []
    passed = 0
    for name, note, detail in results:
        want = EXPECT.get(name, "OK")
        match = note == want
        passed += 1 if match else 0
        rows.append((name, note, "as-expected" if match else f"EXPECTED {want}", detail))
    return passed, rows


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] == "build":
        out = Path(args[1]) if len(args) > 1 else OUT
        return build_all(out)
    if args and args[0] == "run":
        out = Path(args[1]) if len(args) > 1 else OUT
        return run_all(out)
    with cf.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(one, CASES))
    passed, rows = verdict(results)
    print(f"WASI-PARITY: {passed}/{len(rows)} matching expectation")
    for name, note, match, detail in rows:
        print(f"{note:12s} {match:16s} {name} {detail[:150]}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
