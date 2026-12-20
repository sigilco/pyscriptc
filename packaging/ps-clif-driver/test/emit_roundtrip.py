#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""End-to-end validation of the dev-tier pipeline: Python source lowered
through mirlower, emitted as CLIF by pyscriptc.clifemit, compiled to an
object by ps-clif-driver, linked against a C harness with a stubbed
ps_raise_code, and run.

Usage: python3 packaging/ps-clif-driver/test/emit_roundtrip.py

Requires the shim built (cargo build --release) and cc on PATH. Runs the
scalar-slice fixtures: straight-line checked arithmetic with a branch
(tiny2/addmul) and a mutating while loop (tiny3/sumto).
"""

import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))

from pyscriptc.clifemit import emit_clif_function  # noqa: E402
from pyscriptc.lower import lower_file  # noqa: E402
from pyscriptc.mirlower import lower_module  # noqa: E402

DRIVER = HERE.parent / "target" / "release" / "ps-clif-driver"

ADDMUL = """def addmul(a: int, b: int) -> int:
    c: int = a * b + 7
    if c > 10:
        return c
    return 0
"""

SUMTO = """def sumto(n: int) -> int:
    total: int = 0
    i: int = 1
    while i <= n:
        total = total + i
        i = i + 1
    return total
"""

HARNESS = """#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <limits.h>

void ps_raise_code(int code) {
    printf("raise %d\\n", code);
    exit(3);
}

extern int64_t addmul(int64_t, int64_t);
extern int64_t sumto(int64_t);
int main(void) {
    printf("%ld\\n", addmul(3, 4));
    printf("%ld\\n", addmul(1, 1));
    printf("%ld\\n", sumto(10));
    printf("%ld\\n", sumto(100));
    printf("%ld\\n", sumto(0));
    printf("%ld\\n", addmul(INT64_MAX, 2));
    printf("unreached\\n");
    return 0;
}
"""

EXPECTED = """19
0
55
5050
0
raise 1
"""


def slots_of(module: dict, name: str) -> int:
    for f in module["functions"]:
        if f.get("name") == name:
            return sum(1 for local in f.get("locals", []) if local.get("type", {}).get("kind") != "none")
    return 0


def main() -> int:
    if not DRIVER.exists():
        print(f"shim not built: {DRIVER} — run cargo build --release first", file=sys.stderr)
        return 1
    work = Path(tempfile.mkdtemp(prefix="ps-clif-roundtrip-"))
    clif_parts = []
    for source, text in (("addmul", ADDMUL), ("sumto", SUMTO)):
        src = work / f"{source}.py"
        src.write_text(text)
        module, _ = lower_file(str(src))
        mir = lower_module(module)
        if mir.skipped:
            print(f"{source}: outside the slice: {mir.skipped}", file=sys.stderr)
            return 1
        for fn in mir.functions:
            clif_parts.append(emit_clif_function(fn, slots_of(module, fn.name)))
    clif = work / "prog.clif"
    clif.write_text("\n".join(clif_parts))
    obj = work / "prog.o"
    subprocess.run([str(DRIVER), str(clif), "-o", str(obj)], check=True)
    harness = work / "main.c"
    harness.write_text(HARNESS)
    binary = work / "prog"
    subprocess.run(["cc", str(harness), str(obj), "-o", str(binary)], check=True)
    run = subprocess.run([str(binary)], capture_output=True, text=True)
    if run.stdout != EXPECTED or run.returncode != 3:
        print(f"FAILED: got rc={run.returncode} out=[{run.stdout}]", file=sys.stderr)
        return 1
    print("roundtrip ok: addmul/sumto byte-expected through Python -> MIR -> CLIF -> object -> binary")
    return 0


if __name__ == "__main__":
    sys.exit(main())
