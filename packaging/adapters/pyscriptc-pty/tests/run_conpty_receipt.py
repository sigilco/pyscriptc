# SPDX-License-Identifier: Apache-2.0
"""Execute the prebuilt ConPTY receipt on a real Windows host.

The CI ubuntu lane cross-compiles `conpty_probe.exe` and `conpty_child.exe`;
this runner copies the child behind a path containing spaces and executes the
probe on Windows. The spaced path is deliberate: it exercises the backend's
CreateProcess command-line quoting as part of the runtime receipt.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: run_conpty_receipt.py RECEIPT_DIR", file=sys.stderr)
        return 2
    root = Path(sys.argv[1])
    probe = root / "conpty_probe.exe"
    child = root / "conpty_child.exe"
    if not probe.exists() or not child.exists():
        print(f"missing receipt binaries in {root}", file=sys.stderr)
        return 2
    spaced_dir = root / "space dir"
    spaced_dir.mkdir(parents=True, exist_ok=True)
    spaced_child = spaced_dir / "conpty child.exe"
    shutil.copyfile(child, spaced_child)
    proc = subprocess.run([str(probe), str(spaced_child)], capture_output=True, timeout=30)
    sys.stdout.write(proc.stdout.decode("utf-8", "replace"))
    sys.stderr.write(proc.stderr.decode("utf-8", "replace"))
    if proc.returncode != 0:
        print(f"conpty receipt failed with exit code {proc.returncode}")
        return 1
    if "conpty-spawn-read-write-resize-reap: PASS" not in proc.stdout.decode("utf-8", "replace"):
        print("conpty receipt did not print its pass line")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
