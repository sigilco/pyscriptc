# SPDX-License-Identifier: Apache-2.0
"""PurePath join drops single-dot segments (issue #2086).

`.` / `x` is `x`, `a` / `.` is `a`, `.` / `.` is `.`, and glob over a dot
receiver yields `name` rather than `./name`. Both sides run this same
program and the lane byte-compares stdout.
"""

from pathlib import Path

print(str(Path(".") / "x"))
print(str(Path("a") / "."))
print(str(Path(".") / "."))
print(str(Path("a") / "b" / "c"))

base = Path(".")
names: list[str] = []
for f in base.glob("path_join_dots.py"):
    names.append(str(f))
print(str(sorted(names)))
