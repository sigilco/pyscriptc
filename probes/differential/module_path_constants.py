"""Module-level path constants fold at compile time and stay visible in
function bodies: the `Path(__file__).resolve().parent` shape dependency-free
scripts use for resource anchoring, plus joins, chained constants, and the
string attributes. Only stable parts print here: the compile-time freeze of
`__file__` matches the oracle because both run from the same tree.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
NAME = ROOT.name
DEEP = DATA / "sub" / "file.txt"


def run() -> None:
    print(NAME)
    print(DATA.name)
    print(DEEP.name)
    print(DEEP.stem)
    print(DEEP.suffix)
    print(str(DATA).endswith("data"))
    inner: Path = DATA / "x"
    print(inner.name)
    print(len(str(DATA)) > len(str(ROOT)))
