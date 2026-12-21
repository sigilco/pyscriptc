# SPDX-License-Identifier: Apache-2.0
"""Generate the self-contained compile-native driver of the parser lane (#2366).

The parser ships as a package (`pyscriptc.parser`), and multi-module native
compilation is the import-closure work item: single-file compiles cannot
close over sibling modules natively yet. The compile-native receipt therefore
inlines the parser modules into one self-contained driver and compiles that:
it proves the parser code itself is subset-compilable end to end, zero
island. The merge drops the cross-module imports, dedupes the shared
OPERATORS constant and the duplicated name-scanning helpers, and appends a
file-in/dump-out main.

Usage:

    uv run python scripts/parser_inline_driver.py OUT.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARSER = ROOT / "src" / "pyscriptc" / "parser"

DROP = (
    "from dataclasses import dataclass",
    "from pyscriptc.parser.tokens import Tok",
    "from pyscriptc.parser.fstrings import scan_fstring",
)

OPS = """OPERATORS: tuple[str, ...] = (
    "**=", "//=", "<<=", ">>=", "...", ":=",
    "!=", "==", "<=", ">=", "<<", ">>", "**", "//", "->",
    "+=", "-=", "*=", "/=", "%=", "@=", "&=", "|=", "^=",
    "+", "-", "*", "/", "%", "@", "&", "|", "^", "~", "<", ">", "=",
    "(", ")", "[", "]", "{", "}", ",", ":", ";", ".",
)"""

DRIVER = """

def main() -> None:
    path = sys.argv[1]
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    rendered: str = dump(tokenize(source))
    sys.stdout.write(rendered)


main()
"""

HELPERS = """def _is_name_start(ch: str) -> bool:
    return ch == "_" or ch.isalpha()


def _is_name_char(ch: str) -> bool:
    return ch == "_" or ch.isalnum()"""


def build() -> str:
    parts: list[str] = []
    for name in ("tokens.py", "fstrings.py", "tokenizer.py"):
        lines = (PARSER / name).read_text(encoding="utf-8").splitlines()
        keep: list[str] = []
        skip_ops = False
        for ln in lines:
            if ln in DROP:
                continue
            if ln.startswith("OPERATORS"):
                skip_ops = True
                continue
            if skip_ops:
                if ln.startswith(")"):
                    skip_ops = False
                continue
            keep.append(ln)
        parts.append("\n".join(keep))
    merged = "import sys\nfrom dataclasses import dataclass\n\n" + OPS + "\n\n" + "\n\n".join(parts) + DRIVER
    # the helper pair exists in both scanner modules; keep the first copy
    first_end = merged.index(HELPERS) + len(HELPERS)
    rest = merged[first_end:]
    dup = rest.find(HELPERS)
    if dup >= 0:
        abs_pos = first_end + dup
        merged = merged[:abs_pos] + merged[abs_pos + len(HELPERS) :]
    return merged


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: parser_inline_driver.py OUT.py", file=sys.stderr)
        return 2
    Path(sys.argv[1]).write_text(build(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
