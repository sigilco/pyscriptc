"""The differential oracle harness of the native parser lane (#2366).

CPython-side dev tooling: compares the native tokenizer against the stdlib
`tokenize` oracle. This module is not part of the compilable surface - it
exists so the parity harness has a home inside the package; the compile
target is tokenizer/fstrings/tokens only.
"""

import difflib
import io
import tokenize as py_tokenize

from pyscriptc.parser.tokenizer import dump, tokenize


def oracle_dump(source: str) -> str:
    """Render CPython's own tokenize output in the harness shape."""
    names = py_tokenize.tok_name
    out: list[str] = []
    try:
        for tok in py_tokenize.generate_tokens(io.StringIO(source).readline):
            out.append(f"{names[tok.type]}|{tok.string!r}|{tok.start[0]},{tok.start[1]}|{tok.end[0]},{tok.end[1]}")
    except Exception as exc:
        out.append(f"ERROR|{exc!r}")
    return "\n".join(out) + "\n"


def diff_oracle(source: str) -> str:
    """Empty string when the two token streams agree, else a unified diff."""
    mine = dump(tokenize(source))
    theirs = oracle_dump(source)
    if mine == theirs:
        return ""
    return "".join(
        difflib.unified_diff(theirs.splitlines(keepends=True), mine.splitlines(keepends=True), "oracle", "native")
    )
