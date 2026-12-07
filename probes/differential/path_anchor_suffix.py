# SPDX-License-Identifier: Apache-2.0
"""Path.anchor, Path.with_suffix and print of a Path.

anchor is the root of an absolute path — POSIX keeps exactly two leading
slashes — and empty for a relative one. with_suffix swaps the basename's
last suffix, raising CPython's ValueError messages for a suffix without
the dot and for a path with an empty name. print of a Path answers its
str form. Both sides run this same program and the lane byte-compares
stdout.
"""

from pathlib import Path

print(repr(Path("/a/b").anchor), repr(Path("//a/b").anchor), repr(Path("rel/x").anchor))
print(repr(Path("///a").anchor), repr(Path("/").anchor), repr(Path("").anchor))
print(Path("readme.md").with_suffix(".txt"), Path("x/r.md").with_suffix(""))
print(Path("a.b.c").with_suffix(".d"), Path(".hidden").with_suffix(".x"))
print(Path("/usr/lib/sys.py"))
try:
    print(Path("readme.md").with_suffix("txt"))
except ValueError as e:
    print("VE:", e)
try:
    print(Path("/").with_suffix(".txt"))
except ValueError as e:
    print("VE2:", e)
