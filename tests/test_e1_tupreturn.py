"""A function annotated to return a fixed-shape tuple produces correct output (issue #1829 regression pin)."""

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

_SOURCE = (
    "def make() -> tuple[int, int]:\n"
    '    print("made")\n'
    "    return (1, 2)\n"
    "\n"
    "def use() -> int:\n"
    "    t = make()\n"
    "    print(t)\n"
    "    print(t[0], t[1])\n"
    "    for x in t:\n"
    "        print(x)\n"
    "    a, b = make()\n"
    "    print(a, b)\n"
    "    return 0\n"
    "\n"
    "def main() -> int:\n"
    "    make()\n"
    "    use()\n"
    "    return 0\n"
)


def test_tuple_returning_function_output_byte_exact(tmp_path: Path) -> None:
    """The #1829 repro: the plain call, the stored value, indexing,
    iteration and unpacking all print, byte-exact against CPython."""
    case = write_case(tmp_path, "case.py", _SOURCE)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout
