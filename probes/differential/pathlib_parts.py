# SPDX-License-Identifier: Apache-2.0
"""Path.parts: the anchor plus each name, collapsing slashes and dots.

The probe covers the shapes CPython's parser distinguishes: the root
anchor, a relative path, trailing and doubled slashes, single dots in
the middle (which drop), `..` (which stays), the POSIX double-slash
anchor, indexing, len and iteration. Everything printed is a fact both
sides agree on; the lane byte-compares stdout, stderr and the exit code
against the pinned CPython.
"""

from pathlib import Path


def show(label: str, p: Path) -> None:
    print(label, len(p.parts))


def run() -> int:
    p: Path = Path("/a/b/c.txt")
    print(len(p.parts))
    print(p.parts[0])
    print(p.parts[1])
    print(p.parts[3])
    for part in p.parts:
        print(part)
    show("root", Path("/"))
    show("plain", Path("a"))
    show("trailing", Path("a/b/"))
    show("collapsed", Path("a//b"))
    show("dotmid", Path("a/./b"))
    show("dotdot", Path("a/../b"))
    show("double-slash", Path("//x/y"))
    q: Path = Path("rel/dir")
    print(q.parts[0])
    return 0


run()
