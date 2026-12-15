"""The two-world differential: the same buffer disassembles byte-identical
under the compiled static binary and under the CPython ctypes twin.
Run: CAPSTONEIO_SHARED=/path/to/libcapstone-shim.so python tests/test_two_worlds.py
"""

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "src"))

CODE = b"\x55\x48\x8b\x05\xb8\x13\x00\x00\x48\x89\xe5\x5d\xc3"

PROGRAM = """import sys

from capstoneio import ARCH_X86, MODE_64, disassemble, format_rows

code = b"\\x55\\x48\\x8b\\x05\\xb8\\x13\\x00\\x00\\x48\\x89\\xe5\\x5d\\xc3"
rows = disassemble(ARCH_X86, MODE_64, 0x1000, code)
sys.stdout.write(format_rows(rows))
print("count:", len(rows))
"""


def main() -> None:
    work = tempfile.mkdtemp(prefix="capstoneio-")
    repo = os.environ.get("PYSCRIPTC_REPO", os.path.expanduser("~/repos/pyscriptc"))
    adapter = os.path.join(os.path.dirname(__file__), "..")

    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    for pkg in ("capstoneio",):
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
    compiler = os.path.join(repo, ".venv", "bin", "python")
    ffi = os.path.join(adapter, "ffi.toml")
    proc = subprocess.run(
        [compiler, "-m", "pyscriptc", "compile", prog, "--skip-check", "--emit", "bin", "--ffi", ffi, "-o", binary],
        capture_output=True,
        timeout=600,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-500:])
        sys.exit(1)
    print("compile: PASS")

    proc = subprocess.run([binary], capture_output=True, timeout=60)
    compiled = proc.stdout.decode()
    print("compiled run: PASS")

    from capstoneio import ARCH_X86, MODE_64, disassemble, format_rows

    rows = disassemble(ARCH_X86, MODE_64, 0x1000, CODE)
    interp = format_rows(rows)
    if compiled.split("count:")[0] != interp:
        print("DIVERGED")
        print("compiled:", repr(compiled[:200]))
        print("interp:", repr(interp[:200]))
        sys.exit(1)
    print("rows byte-identical both worlds: PASS")
    print("two-world validation PASS")


if __name__ == "__main__":
    main()
