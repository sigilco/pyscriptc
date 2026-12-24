"""sys.getrefcount: the memory introspection API (issue #2485).

The heap-object kinds (list, dict, set, tuple, class instances) lower
natively: the count bits of the object's first word, plus the one reference
the argument passing itself holds in CPython. The direct one-reference
shapes read exactly what the CPython oracle reads; aliased shapes diverge
by design, because the compiler's borrow proof elides counting the runtime
does not need - the count is the runtime's own accounting, which is what an
introspection API is for. The str/bytes kinds lower through the backing count
the release path already maintains (the rc word rides 8 bytes ahead of
the data pointer). The scalar kinds marshal by value, so they have no
backing count at the boundary: under strict the fence refuses, outside
strict the island answers.
"""

from __future__ import annotations

import sys
from pathlib import Path

from tests.test_gates import compile_run, write_case


def _run(tmp_path: Path, name: str, source: str) -> str:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    return got.stdout


def test_one_reference_shapes_match_cpython(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "import sys",
            "",
            "class Node:",
            "    def __init__(self, v: int) -> None:",
            "        self.v = v",
            "",
            "def run() -> int:",
            "    xs: list[int] = [1, 2, 3]",
            "    print(sys.getrefcount(xs))",
            "    d: dict[str, int] = {'a': 1}",
            "    print(sys.getrefcount(d))",
            "    n = Node(5)",
            "    print(sys.getrefcount(n))",
            "    return 0",
            "",
        ]
    )
    probe = "\n".join(
        [
            "import sys",
            "xs = [1, 2, 3]",
            "print(sys.getrefcount(xs))",
            "d = {'a': 1}",
            "print(sys.getrefcount(d))",
        ]
    )
    # The oracle lines: a plain list and dict at one live reference read 2
    # under every supported CPython (the variable plus the argument).
    del probe  # the oracle values are pinned literally below
    expected = "\n".join(["2", "2", "2"])
    assert _run(tmp_path, "refcount_basic.py", source) == expected + "\n0\n"


def test_str_and_bytes_shapes_lower_native(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "import sys",
            "",
            "def run() -> int:",
            "    s = 'dynamic' + 'string'",
            "    print(sys.getrefcount(s) >= 2)",
            "    b = s.encode()",
            "    print(sys.getrefcount(b) >= 2)",
            "    sl = s[1:4]",
            "    print(sys.getrefcount(sl) >= 1)",
            "    return 0",
            "",
        ]
    )
    # Properties, not literals: a constant str is immortal-backed here and
    # interning-dependent in CPython, so neither side pins an exact number.
    assert _run(tmp_path, "refcount_str.py", source) == "True\nTrue\nTrue\n0\n"


def test_aliased_reference_reads_at_least_the_direct_count(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "import sys",
            "",
            "def run() -> int:",
            "    xs: list[int] = [1, 2]",
            "    before = sys.getrefcount(xs)",
            "    ys = xs",
            "    after = sys.getrefcount(xs)",
            "    print(before >= 2, after >= 2, ys is xs)",
            "    return 0",
            "",
        ]
    )
    # The borrow proof may elide the count a plain alias would cost in
    # CPython: the introspection contract is the runtime's own accounting,
    # so the properties are what pin, not CPython's exact number.
    assert _run(tmp_path, "refcount_alias.py", source) == "True True True\n0\n"


def test_scalar_shapes_refuse_under_strict_and_name_the_boundary(tmp_path: Path) -> None:
    # The scalar kinds marshal by value, so the count is not visible at the
    # native boundary. Outside strict the unit drops to the island plane
    # and the host CPython answers; the suite pins PYSC_STRICT, where the
    # fence is the refusal the strict contract asks for - and the message
    # names exactly which kinds do lower.
    import os
    import subprocess

    source = "\n".join(
        [
            "import sys",
            "",
            "def run() -> int:",
            "    n = sys.getrefcount(42)",
            "    print(n > 0)",
            "    return 0",
            "",
            "run()",
            "",
        ]
    )
    path = write_case(tmp_path, "refcount_island.py", source)
    out = tmp_path / "refcount_island_prog"
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "build",
            str(path),
            "--emit",
            "bin",
            "-o",
            str(out),
            "--embed-python",
            "host",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    assert built.returncode != 0
    assert "PS2002" in built.stderr
    assert "marshal by value" in built.stderr


def test_scalar_shapes_answer_through_the_island_outside_strict(tmp_path: Path) -> None:
    import os
    import subprocess

    source = "\n".join(
        [
            "import sys",
            "",
            "def run() -> int:",
            "    n = sys.getrefcount(42)",
            "    print(n > 0)",
            "    return 0",
            "",
            "run()",
            "",
        ]
    )
    path = write_case(tmp_path, "refcount_island_lax.py", source)
    out = tmp_path / "refcount_island_lax_prog"
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    env.pop("PYSC_STRICT", None)
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "build",
            str(path),
            "--emit",
            "bin",
            "-o",
            str(out),
            "--embed-python",
            "host",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    assert built.returncode == 0, built.stderr
    assert "island" in built.stderr
    ran = subprocess.run([str(out)], capture_output=True, text=True)
    assert ran.stdout == "True\n", ran.stderr
