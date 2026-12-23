"""Compile the runtime's zig units to plain target objects for the clang harnesses.

Several probe tests link the runtime with a bare clang: they glob `runtime/*.c`
and compile the units directly, which no longer links once the object core, the
sequence and map cores, the method surfaces and the exception machinery live in
zig. No C compiler parses zig source, so the tests compile the units with
`zig build-obj` exactly as the driver does - same flags, one object per unit -
and add the objects to the clang link, which takes them like any target object.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from pyscriptc import zigshim


def compile_zig_units(runtime: Path, out_dir: Path) -> list[str]:
    """One object per `ps_*.zig` unit, in the driver's own flag spelling."""
    zigshim.ensure_on_path()
    zig_bin = zigshim.resolve_zig()
    assert zig_bin is not None, "the runtime carries zig units; pip install ziglang"
    objects: list[str] = []
    for zig_source in sorted(runtime.glob("ps_*.zig")):
        obj = out_dir / f"{zig_source.stem}.zig.o"
        done = subprocess.run(
            [
                zig_bin,
                "build-obj",
                "-O",
                "ReleaseSafe",
                "-lc",
                "-fno-stack-check",
                # the driver strips debug info out of the units unless
                # --debug-info asked for it (#2464)
                "-fstrip",
                str(zig_source),
                f"-femit-bin={obj}",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert done.returncode == 0, f"{zig_source.name}: {done.stderr}"
        objects.append(str(obj))
    return objects
