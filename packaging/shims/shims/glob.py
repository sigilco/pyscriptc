"""globnative: the glob/fnmatch matching core, compile-native in both worlds.

The showcase-tier scoping verdicts (#1917) name glob as one of the stdlib
lanes meson/aws-cli migrations need. The matching semantics are pure
string scanning - exactly the typed-transform shape the compiler exists
for - and the directory side rides os.walk/os.listdir, both already in
the lowered subset.

Scope honesty: this is the matching core real build/config tooling uses -
`*` (within a component), `**` (recursive across components), `?`,
`[seq]`/`[!seq]` character classes. Corner semantics CPython carries for
syntactically exotic patterns (backslash escapes on posix, brace
expansion which is bash not glob) are deliberately out.
"""

from __future__ import annotations

import os
import sys


def _match_class(chars: str, ch: str) -> bool:
    """One character class body: `a-z0-9` ranges and literals, after the
    leading `!` has already been consumed by the caller."""
    i = 0
    n = len(chars)
    hit = False
    while i < n:
        if i + 2 < n and chars[i + 1] == "-":
            if chars[i] <= ch <= chars[i + 2]:
                hit = True
            i += 3
        else:
            if chars[i] == ch:
                hit = True
            i += 1
    return hit


def fnmatchcase(name: str, pattern: str) -> bool:
    """fnmatch's case-sensitive matcher over one path component string.

    Iterative two-cursor scan with star backtracking - the classic
    wildcard matcher, no regex. `[seq]` and `[!seq]` classes included.
    """
    return _match_here(name, 0, pattern, 0)


def _match_here(name: str, ni: int, pat: str, pi: int) -> bool:
    """Recursive matcher: the recursion depth is the pattern length, which
    for real glob patterns is tens of characters - no stack concern."""
    nn = len(name)
    np = len(pat)
    while pi < np:
        pc = pat[pi]
        if pc == "*":
            # collapse consecutive stars - same semantics, less backtracking
            while pi + 1 < np and pat[pi + 1] == "*":
                pi += 1
            if pi + 1 == np:
                return True  # trailing star matches the rest
            k = ni
            while k <= nn:
                if _match_here(name, k, pat, pi + 1):
                    return True
                k += 1
            return False
        if ni >= nn:
            return False
        if pc == "?":
            ni += 1
            pi += 1
            continue
        if pc == "[":
            end = pi + 1
            negate = False
            if end < np and pat[end] in ("!", "^"):
                negate = True
                end += 1
            start = end
            # a leading ] is a literal in posix classes
            if end < np and pat[end] == "]":
                end += 1
            while end < np and pat[end] != "]":
                end += 1
            if end >= np:
                # unterminated class: treat the bracket as a literal
                if name[ni] != "[":
                    return False
                ni += 1
                pi += 1
                continue
            body = pat[start:end]
            hit = _match_class(body, name[ni])
            if negate:
                hit = not hit
            if not hit:
                return False
            ni += 1
            pi = end + 1
            continue
        if name[ni] != pc:
            return False
        ni += 1
        pi += 1
    return ni == nn


def _match_component(name: str, pattern: str) -> bool:
    """fnmatchcase over one path component: `*` must not cross a slash,
    which component-wise matching enforces by construction."""
    return fnmatchcase(name, pattern)


def _split_components(path: str) -> list[str]:
    parts: list[str] = []
    for piece in path.split("/"):
        if piece != "":
            parts.append(piece)
    return parts


def _match_path(relpath: str, pattern: str) -> bool:
    """The full-path match: component-wise, with `**` spanning zero or
    more components and every other pattern component matching exactly
    one path component."""
    parts = _split_components(relpath)
    pats = _split_components(pattern)
    return _match_parts(parts, 0, pats, 0)


def _match_parts(parts: list[str], ni: int, pats: list[str], pi: int) -> bool:
    np = len(pats)
    nn = len(parts)
    while pi < np:
        pc = pats[pi]
        if pc == "**":
            if pi + 1 == np:
                return True
            k = ni
            while k <= nn:
                if _match_parts(parts, k, pats, pi + 1):
                    return True
                k += 1
            return False
        if ni >= nn:
            return False
        if not _match_component(parts[ni], pc):
            return False
        ni += 1
        pi += 1
    return ni == nn


def glob(pattern: str, root: str) -> list[str]:
    """The materialized match list under root, sorted for determinism.

    `**` anywhere in the pattern walks the whole tree; a pattern without
    magic in its head takes the direct path probe. Answers paths relative
    to root, forward-slashed, the way build tooling consumes them.
    """
    # os.walk materializes the whole tree in the lowered subset, so one
    # walk serves recursive and plain patterns alike; the component
    # matcher already enforces depth exactly for non-`**` patterns.
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        rel = dirpath[len(root) :].strip("/")
        for fname in filenames:
            if rel == "":
                entry = fname
            else:
                entry = rel + "/" + fname
            if _match_path(entry, pattern):
                out.append(entry)
    return out


def main(argv: list[str]) -> int:
    """CLI receipt: the matcher battery plus a real tree glob."""
    cases = [
        ("foo.py", "*.py", True),
        ("foo.pyc", "*.py", False),
        ("abc", "a?c", True),
        ("ac", "a?c", False),
        ("b", "[abc]", True),
        ("d", "[abc]", False),
        ("d", "[!abc]", True),
        ("b", "[!abc]", False),
        ("f", "[a-f]", True),
        ("z", "[a-f]", False),
        ("src/main.py", "src/*.py", True),
        ("src/sub/main.py", "src/*.py", False),
        ("src/sub/main.py", "src/**/*.py", True),
        ("src/main.py", "src/**/*.py", True),
        ("deep/a/b/c.txt", "**/c.txt", True),
        ("c.txt", "**/c.txt", True),
    ]
    failures = 0
    for name, pat, want in cases:
        if "/" in name or "/" in pat:
            got = _match_path(name, pat)
        else:
            got = fnmatchcase(name, pat)
        flag = "ok" if got == want else "FAIL"
        if got != want:
            failures += 1
        print("match", name, pat, str(got).lower(), flag)
    print("failures:", failures)
    if len(argv) > 2:
        found = glob(argv[2], argv[1])
        print("glob hits:", len(found))
        for hit in found:
            print("hit:", hit)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
