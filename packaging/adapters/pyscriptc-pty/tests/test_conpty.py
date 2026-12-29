# SPDX-License-Identifier: Apache-2.0
"""ConPTY backend compile-shape receipt.

There is no Windows host in this lane, so the runtime claim comes from the
real-windows CI receipt instead. This test verifies the separate native
ConPTY translation unit against the real Windows headers and checks that
ffi-windows.toml exposes exactly the same typed ptyio_low surface as the
POSIX manifest. Run with
    python packaging/adapters/pyscriptc-pty/tests/test_conpty.py
Exits 0 on pass, 1 otherwise."""

import os
import re
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", "..", ".."))


def manifest_surface(path: str) -> list[str]:
    with open(path) as fh:
        text = fh.read()
    return re.findall(r'^name = "([^"]+)"', text, re.M)


def main() -> int:
    posix = manifest_surface(os.path.join(here, "ffi.toml"))
    windows = manifest_surface(os.path.join(here, "ffi-windows.toml"))
    if posix != windows:
        print("manifest surfaces differ:", posix, windows)
        return 1
    with open(os.path.join(here, "ffi.toml")) as fh:
        posix_text = fh.read()
    with open(os.path.join(here, "ffi-windows.toml")) as fh:
        windows_text = fh.read()
    if 'name = "PTYIO_WINDOWS"\ntype = "int"\nvalue = 0' not in posix_text:
        print("posix manifest lost PTYIO_WINDOWS=0")
        return 1
    if 'name = "PTYIO_WINDOWS"\ntype = "int"\nvalue = 1' not in windows_text:
        print("windows manifest lost PTYIO_WINDOWS=1")
        return 1
    zig = shutil.which("zig")
    if zig is None:
        print("zig not found")
        return 1
    work = tempfile.mkdtemp(prefix="pty-conpty-")
    obj = os.path.join(work, "ps_ffi_pty_conpty.o")
    proc = subprocess.run(
        [
            zig,
            "cc",
            "-target",
            "x86_64-windows-gnu",
            "-I",
            os.path.join(repo, "src", "pyscriptc", "runtime"),
            "-c",
            os.path.join(here, "ps_ffi_pty_conpty.c"),
            "-o",
            obj,
        ],
        capture_output=True,
        timeout=120,
    )
    if proc.returncode != 0:
        print(proc.stderr.decode()[-2000:])
        return 1
    if not os.path.isfile(obj) or os.path.getsize(obj) == 0:
        print("cross-compile produced no object")
        return 1
    dll = os.path.join(work, "pty-shim.dll")
    proc = subprocess.run(
        [
            zig,
            "cc",
            "-target",
            "x86_64-windows-gnu",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            os.path.join(repo, "src", "pyscriptc", "runtime"),
            "-shared",
            os.path.join(here, "ps_ffi_pty_conpty.c"),
            os.path.join(here, "ps_rt_stub.c"),
            "-o",
            dll,
        ],
        capture_output=True,
        timeout=120,
    )
    if proc.returncode != 0:
        print(proc.stderr.decode()[-2000:])
        return 1
    if not os.path.isfile(dll) or os.path.getsize(dll) == 0:
        print("cross-link produced no ctypes dll")
        return 1
    child_exe = os.path.join(work, "conpty_child.exe")
    probe_exe = os.path.join(work, "conpty_probe.exe")
    proc = subprocess.run(
        [
            zig,
            "cc",
            "-target",
            "x86_64-windows-gnu",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            os.path.join(here, "tests", "conpty_child.c"),
            "-o",
            child_exe,
        ],
        capture_output=True,
        timeout=120,
    )
    if proc.returncode != 0:
        print(proc.stderr.decode()[-2000:])
        return 1
    proc = subprocess.run(
        [
            zig,
            "cc",
            "-target",
            "x86_64-windows-gnu",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            os.path.join(repo, "src", "pyscriptc", "runtime"),
            os.path.join(here, "tests", "conpty_probe.c"),
            os.path.join(here, "ps_ffi_pty_conpty.c"),
            os.path.join(here, "ps_rt_stub.c"),
            "-o",
            probe_exe,
        ],
        capture_output=True,
        timeout=120,
    )
    if proc.returncode != 0:
        print(proc.stderr.decode()[-2000:])
        return 1
    if not os.path.isfile(child_exe) or not os.path.isfile(probe_exe):
        print("conpty receipt cross-compile produced no executables")
        return 1

    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(repo, "src", "ptylib"), os.path.join(prog, "ptylib"))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write("import ptyio_low\nfrom ptylib import spawn\n\nprint(ptyio_low.PTYIO_WINDOWS)\n")
    candidates = [
        os.path.join(repo, ".venv", "bin", "python"),
        os.path.expanduser("~/repos/pyscriptc/.venv/bin/python"),
        sys.executable,
    ]
    compiler = sys.executable
    for cand in candidates:
        if os.path.isfile(cand):
            compiler = cand
            break
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(repo, "src")
    exe = os.path.join(work, "prog.exe")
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
            "--ffi",
            os.path.join(here, "ffi-windows.toml"),
            "--target",
            "x86_64-windows-gnu",
            "--driver",
            "zig",
            "-o",
            exe,
        ],
        capture_output=True,
        timeout=300,
        env=env,
    )
    if proc.returncode != 0:
        print(proc.stderr.decode()[-2000:])
        return 1
    if not os.path.isfile(exe) or os.path.getsize(exe) == 0:
        print("pyscriptc windows-gnu link produced no exe")
        return 1
    print("ConPTY windows-gnu compile shape: PASS")
    print("ConPTY ctypes dll link shape: PASS")
    print("pyscriptc windows-gnu link shape: PASS")
    print("typed ABI surface parity: PASS")
    print("real-windows receipt compile shape: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
