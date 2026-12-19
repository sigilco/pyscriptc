"""Run compiled test binaries under a deterministic memory layout.

ASan-instrumented binaries crash intermittently at startup on kernels with
high-entropy address-space randomization: the compiler-rt shadow-memory
layout collides with the randomized mmap placement (locally roughly one run
in four segfaults before main; with randomization off the rate is zero).
The crash is environmental, not a defect in the binary under test, and no
test exercises address-space layout - so the standard mitigation, executing
under `setarch -R`, is behavior-preserving for every binary the suite runs.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

_SETARCH = shutil.which("setarch")


def run_binary(binary: Path, *args, **kwargs) -> subprocess.CompletedProcess:
    argv = [str(binary)]
    if _SETARCH is not None and sys.platform.startswith("linux"):
        argv = [_SETARCH, "-R", str(binary)]
    return subprocess.run(argv, *args, **kwargs)
