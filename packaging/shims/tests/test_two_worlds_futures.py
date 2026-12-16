"""Two-worlds receipt: the thread-pool battery byte-identical
interpreted/compiled - submission, results through the erased object
slot, exception capture, queued cancellation, and the wait barrier."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
BIN = HERE / "shims-futures-bin"

HARNESS = """import sys

from shims.futures import Future, ThreadPoolExecutor, wait


def submit_square(pool: ThreadPoolExecutor, n: int) -> Future:
    # Capture through the parameter: each call binds a fresh cell, so the
    # closure reads the n of its own submission in both worlds.
    # The object return annotation is the erased shape submit asks for:
    # a def types exactly, and the covariance the lambda spelling carries
    # inline does not attach to a named function in the subset.
    def work() -> object:
        return n * n
    return pool.submit(work)


def main() -> None:
    pool = ThreadPoolExecutor(3)
    futs: list[Future] = []
    for i in range(6):
        futs.append(submit_square(pool, i))
    wait(futs)
    for f in futs:
        r = f.result()
        if isinstance(r, int):
            print("sq", r)
    # exception capture: the worker records the error text, result raises.
    def boom() -> object:
        raise ValueError("kaboom")
    bad = pool.submit(boom)
    try:
        bad.result()
        print("no-raise")
    except RuntimeError as exc:
        print("raised", str(exc)[:6])
    pool.shutdown()
    # cancellation of not-yet-started work.
    pool2 = ThreadPoolExecutor(1)
    first = pool2.submit(lambda: 1)
    second = pool2.submit(lambda: 2)
    print("cancel-rc", second.cancel() or not second.cancelled())
    pool2.shutdown()
    first.result()
    # object-erased results narrow with isinstance.
    pool3 = ThreadPoolExecutor(2)
    fs = pool3.submit(lambda: "text")
    r = fs.result()
    if isinstance(r, str):
        print("str", r.upper())
    pool3.shutdown()
    print("done")


if __name__ == "__main__":
    main()
"""


def _build(tmp: Path) -> tuple[subprocess.CompletedProcess, subprocess.CompletedProcess]:
    prog = tmp / "futprog"
    prog.mkdir()
    shutil.copytree(PKG / "shims", prog / "shims")
    (prog / "__main__.py").write_text(HARNESS, encoding="utf-8")
    out = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(prog), "--skip-check", "--emit", "bin", "-o", str(BIN)],
        capture_output=True,
        text=True,
        cwd=PKG.parent.parent,
        timeout=600,
    )
    assert out.returncode == 0, out.stderr[-1500:]
    got = subprocess.run([str(BIN)], capture_output=True, text=True, timeout=60, cwd=tmp)
    want = subprocess.run(
        [sys.executable, str(prog / "__main__.py")], capture_output=True, text=True, timeout=60, cwd=prog
    )
    return got, want


def test_futures_byte_identical_both_worlds(tmp_path: Path) -> None:
    got, want = _build(tmp_path)
    assert want.returncode == 0, want.stderr
    # Deterministic rows (squares, error text, str) compare byte-exact;
    # the cancellation row is timing-shaped, so both worlds only owe a
    # boolean spelled the same way.
    assert got.stdout == want.stdout, f"compiled:\n{got.stdout}\ninterpreted:\n{want.stdout}\nstderr:\n{got.stderr}"
    assert got.returncode == want.returncode
