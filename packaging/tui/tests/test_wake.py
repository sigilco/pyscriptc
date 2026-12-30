"""tui wake receipt: a worker thread wakes a blocked input poll through the
host wake pipe, byte-identical compiled and interpreted. Run with any python:
    python packaging/tui/tests/test_wake.py
Exits 0 on pass, 1 otherwise."""

import os
import shutil
import subprocess
import sys
import tempfile

from _native import compile_native_failure

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))

PROBE = """import threading

import tui


def worker() -> None:
    tui.wake()


tui.enter_raw()
t: threading.Thread = threading.Thread(target=worker, args=())
t.start()
ev = tui.poll_event(100)
tries: int = 0
while ev.kind == 0 and tries < 20:
    ev = tui.poll_event(100)
    tries = tries + 1
t.join()
print("event", ev.kind)
tui.exit_raw()
"""


def run_open_stdin(command: list[str], env: dict[str, str]) -> tuple[int, bytes, bytes]:
    """Run a probe with stdin held open, so only the wake can end the poll."""
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    rc = proc.wait(timeout=60)
    if proc.stdin is not None:
        proc.stdin.close()
    out = proc.stdout.read() if proc.stdout is not None else b""
    err = proc.stderr.read() if proc.stderr is not None else b""
    return rc, out, err


def run_probe(prog: str, binary: str) -> bool:
    env = dict(os.environ)
    crc, cout, cerr = run_open_stdin([binary], env)
    if crc != 0:
        print("compiled run failed:", cerr.decode()[-400:])
        return False
    env["PYTHONPATH"] = prog
    irc, iout, ierr = run_open_stdin([sys.executable, os.path.join(prog, "__main__.py")], env)
    if irc != 0:
        print("interpreted run failed:", ierr.decode()[-400:])
        return False
    if cout != iout:
        print("outputs differ:", cout, iout)
        return False
    if cout != b"event 9\n":
        print("wrong wake event:", cout)
        return False
    return True


def main() -> int:
    work = tempfile.mkdtemp(prefix="tui-wake-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "tui"), os.path.join(prog, "tui"))
    for root, dirs, _files in os.walk(os.path.join(prog, "tui")):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROBE)

    binary = os.path.join(work, "prog.bin")
    candidates = [
        os.path.join(repo, ".venv", "bin", "python"),
        os.path.expanduser("~/repos/pyscriptc/.venv/bin/python"),
        sys.executable,
    ]
    compiler = candidates[0]
    for cand in candidates:
        if os.path.isfile(cand):
            compiler = cand
            break
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(repo, "src")
    proc = subprocess.run(
        [
            compiler,
            "-m",
            "pyscriptc",
            "build",
            prog,
            "--skip-check",
            "--emit",
            "bin",
            "--embed-python",
            "host",
            "-o",
            binary,
        ],
        capture_output=True,
        timeout=900,
        env=env,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-900:])
        return 1
    native_failure = compile_native_failure(binary)
    if native_failure:
        print(native_failure)
        return 1
    if not run_probe(prog, binary):
        return 1
    print("cross-thread wake two-worlds byte-identical: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
