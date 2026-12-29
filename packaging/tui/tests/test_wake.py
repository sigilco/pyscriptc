"""tui wake receipt: a worker thread wakes a blocked input poll through the
host wake pipe, byte-identical compiled and interpreted. Run with any python:
    python packaging/tui/tests/test_wake.py
Exits 0 on pass, 1 otherwise."""

import os
import shutil
import subprocess
import sys
import tempfile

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


def run_probe(prog: str, binary: str) -> bool:
    env = dict(os.environ)
    compiled = subprocess.run([binary], capture_output=True, timeout=60, input=b"")
    if compiled.returncode != 0:
        print("compiled run failed:", compiled.stderr.decode()[-400:])
        return False
    env["PYTHONPATH"] = prog
    interpreted = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")], capture_output=True, timeout=60, input=b"", env=env
    )
    if interpreted.returncode != 0:
        print("interpreted run failed:", interpreted.stderr.decode()[-400:])
        return False
    if compiled.stdout != interpreted.stdout:
        print("outputs differ:", compiled.stdout, interpreted.stdout)
        return False
    if compiled.stdout != b"event 9\n":
        print("wrong wake event:", compiled.stdout)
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
    print("compile: PASS")
    if not run_probe(prog, binary):
        return 1
    print("cross-thread wake two-worlds byte-identical: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
