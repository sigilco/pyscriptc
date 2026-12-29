# SPDX-License-Identifier: Apache-2.0
# shutil.which is the scalar optional hit-then-fill row. Exercise both the
# module spelling and the from-import spelling the generated row admits.
import shutil
from shutil import which


def run() -> int:
    print(shutil.which("sh"))
    print(which("pyscriptc-missing-binary-xyz") is None)
    print(shutil.which("sh") is not None)
    return 0


raise SystemExit(run())
