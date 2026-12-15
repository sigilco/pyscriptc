"""The two-world differential: the same pty session transcript is
byte-identical under the compiled static binary and under the CPython
ctypes twin.
Run: PTYIO_SHARED=/path/to/libpty-shim.so python tests/test_two_worlds.py
"""

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "src"))

PROGRAM = """import time

from ptylib import spawn


def drain_until(p, marker, tries=200):
    out = b""
    for _ in range(tries):
        out += p.read()
        if marker in out:
            return out
        time.sleep(0.05)
    return out


# session 1: echo round-trip, resize visible inside the terminal, exact
# exit-code reaping
p = spawn("/bin/sh", [], "/tmp", 80, 24, {"PATH": "/usr/bin:/bin", "TERM": "xterm"})
print("spawned: pid-positive", p.pid > 0)
p.write(b"echo ptylib-roundtrip-ok\\n")
out = drain_until(p, b"ptylib-roundtrip-ok")
print("echo roundtrip:", b"ptylib-roundtrip-ok" in out)

p.resize(132, 43)
p.write(b"stty size\\n")
out = drain_until(p, b"43 132")
print("resize visible in-session:", b"43 132" in out)

p.write(b"exit 42\\n")
ok = p.wait()
print("exit reaped:", ok, "code:", p.exit_code, "signal:", p.signal)
p.close()

# session 2: process-group kill answers the signal status
q = spawn("/bin/sh", [], "/tmp", 80, 24, {"PATH": "/usr/bin:/bin", "TERM": "xterm"})
q.write(b"echo kill-session-ready\\n")
drain_until(q, b"kill-session-ready")
q.kill_group(9)
ok = q.wait()
print("group kill reaped:", ok, "signal:", q.signal)
q.close()

print("transcript complete")
"""


def run_session() -> str:
    import time

    from ptylib import spawn

    def drain_until(p, marker, tries=200):
        out = b""
        for _ in range(tries):
            out += p.read()
            if marker in out:
                return out
            time.sleep(0.05)
        return out

    lines = []
    p = spawn("/bin/sh", [], "/tmp", 80, 24, {"PATH": "/usr/bin:/bin", "TERM": "xterm"})
    lines.append("spawned: pid-positive " + str(p.pid > 0))
    p.write(b"echo ptylib-roundtrip-ok\n")
    out = drain_until(p, b"ptylib-roundtrip-ok")
    lines.append("echo roundtrip: " + str(b"ptylib-roundtrip-ok" in out))
    p.resize(132, 43)
    p.write(b"stty size\n")
    out = drain_until(p, b"43 132")
    lines.append("resize visible in-session: " + str(b"43 132" in out))
    p.write(b"exit 42\n")
    ok = p.wait()
    lines.append("exit reaped: " + str(ok) + " code: " + str(p.exit_code) + " signal: " + str(p.signal))
    p.close()
    q = spawn("/bin/sh", [], "/tmp", 80, 24, {"PATH": "/usr/bin:/bin", "TERM": "xterm"})
    q.write(b"echo kill-session-ready\n")
    drain_until(q, b"kill-session-ready")
    q.kill_group(9)
    ok = q.wait()
    lines.append("group kill reaped: " + str(ok) + " signal: " + str(q.signal))
    q.close()
    lines.append("transcript complete")
    return "\n".join(lines) + "\n"


def main() -> None:
    work = tempfile.mkdtemp(prefix="ptyio-")
    repo = os.environ.get("PYSCRIPTC_REPO", os.path.expanduser("~/repos/pyscriptc"))
    adapter = os.path.join(os.path.dirname(__file__), "..")

    prog = os.path.join(work, "ptyprog")
    os.makedirs(prog)
    for pkg in ("ptylib",):
        src_dir = os.path.join(repo, "src", pkg)
        if not os.path.isdir(src_dir):
            src_dir = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "src", pkg)
        dst = os.path.join(prog, pkg)
        os.makedirs(dst)
        for name in os.listdir(src_dir):
            if name.endswith(".py"):
                with open(os.path.join(src_dir, name)) as fh:
                    text = fh.read()
                with open(os.path.join(dst, name), "w") as fh:
                    fh.write(text)
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROGRAM)

    binary = os.path.join(work, "prog.bin")
    compiler = os.environ.get("PYSCRIPTC_COMPILER", os.path.expanduser("~/repos/pyscriptc/.venv/bin/python"))
    ffi = os.path.join(adapter, "ffi.toml")
    proc = subprocess.run(
        [compiler, "-m", "pyscriptc", "compile", prog, "--skip-check", "--emit", "bin", "--ffi", ffi, "-o", binary],
        capture_output=True,
        timeout=600,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-2000:])
        sys.exit(1)
    print("compile: PASS")

    proc = subprocess.run([binary], capture_output=True, timeout=60)
    compiled = proc.stdout.decode()
    if proc.returncode != 0:
        print("compiled run failed rc=", proc.returncode, proc.stderr.decode()[-300:])
        sys.exit(1)
    print("compiled run: PASS")

    interp = run_session()
    if compiled != interp:
        print("DIVERGED")
        print("compiled:", repr(compiled))
        print("interp:", repr(interp))
        sys.exit(1)
    print("transcript byte-identical both worlds: PASS")
    print(compiled, end="")
    print("two-world validation PASS")


if __name__ == "__main__":
    main()
