# ruff: noqa: E501
# SPDX-License-Identifier: Apache-2.0
"""Windows forced-island execution probe (#2264).

The native Windows battery proves the native plane. This probe forces the
threading sample onto the island plane and requires the embedded-CPython
binary to start and print the oracle bytes on the real Windows host.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SOURCE = """import threading

results: list[int] = []
lock = threading.Lock()


def work(n: int) -> None:
    for _ in range(100):
        lock.acquire()
        results.append(n)
        lock.release()


ts: list[threading.Thread] = []
for i in range(3):
    t = threading.Thread(target=work, args=(i,))
    t.start()
    ts.append(t)
for t in ts:
    t.join()
print(len(results), sorted(set(results)))
"""

EXPECTED = b"300 [0, 1, 2]\n"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pysc-win-island-") as td:
        workdir = Path(td)
        source = workdir / "probe_island.py"
        exe = workdir / "probe_island.exe"
        source.write_text(SOURCE, encoding="utf-8")
        compile_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pyscriptc",
                "compile",
                str(source),
                "--force-island",
                "--no-strict",
                "--embed-python",
                "host",
                "--skip-check",
                "--emit",
                "bin",
                "-o",
                str(exe),
            ],
            cwd=ROOT,
            capture_output=True,
            timeout=300,
        )
        if compile_proc.returncode != 0:
            print(
                f"compile failed rc {compile_proc.returncode}: {compile_proc.stderr.decode('utf-8', 'replace')[-1000:]}"
            )
            return 1
        run = subprocess.run([str(exe)], cwd=workdir, capture_output=True, timeout=60)
        stdout = run.stdout.replace(b"\r\n", b"\n")
        if (stdout, run.stderr, run.returncode) != (EXPECTED, b"", 0):
            print(
                f"got stdout {stdout!r} stderr {run.stderr[:300]!r} rc {run.returncode}, "
                f"want {EXPECTED!r} empty stderr rc 0"
            )
            return 1
        print("forced-island probe: OK")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
