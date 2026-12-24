"""list concat and repeat: the ownership admission (issue #2488).

`xs + ys` and `xs * n` build a fresh list the caller owns - the same
construction shape as the slice and sorted family. Before the admission
the lowering emitted the runtime call outside the MIR lane entirely, so
nothing ever released the result: 100k rounds of `[1, 2, 3, 4] + [0] * 252`
peaked at 449 MB. The byte-exactness is the construction's behavior; the
memory regression test caps the process at 20 MB of virtual memory, a
ceiling the leaking shape exceeds by twentyfold.
"""

from __future__ import annotations

import resource
import subprocess
import sys
from pathlib import Path

from tests.test_gates import compile_run, write_case

CONCAT = "\n".join(
    [
        "def main() -> None:",
        "    a = [1, 2, 3]",
        "    b = [4, 5]",
        "    xs = a + b",
        "    print(len(xs))",
        "    print(xs[0])",
        "    print(xs[4])",
        "    ys = a + a",
        "    print(len(ys))",
        "    print(ys[5])",
        "",
    ]
)

CONCAT_COPY = "\n".join(
    [
        "def main() -> None:",
        "    a = [1, 2, 3]",
        "    xs = a + [4]",
        "    xs[0] = 99",
        "    print(a[0])",
        "    print(xs[0])",
        "    print(len(a))",
        "",
    ]
)

REPEAT = "\n".join(
    [
        "def main() -> None:",
        "    a = [1, 2]",
        "    xs = a * 3",
        "    print(len(xs))",
        "    print(xs[0])",
        "    print(xs[5])",
        "    ys = 2 * a",
        "    print(len(ys))",
        "    print(ys[3])",
        "    zs = a * 0",
        "    print(len(zs))",
        "    ws = a * -2",
        "    print(len(ws))",
        "",
    ]
)

REPEAT_COPY = "\n".join(
    [
        "def main() -> None:",
        "    a = [7]",
        "    xs = a * 4",
        "    xs[0] = 99",
        "    xs[1] = 98",
        "    print(a[0])",
        "    print(xs[0])",
        "    print(xs[1])",
        "    print(xs[2])",
        "",
    ]
)

CHAINED = "\n".join(
    [
        "def main() -> None:",
        "    a = [1]",
        "    b = [2]",
        "    c = [3]",
        "    xs = a + b + c + a + b + c",
        "    print(len(xs))",
        "    print(xs[0])",
        "    print(xs[5])",
        "    print(xs[2])",
        "",
    ]
)

STR_LIST = "\n".join(
    [
        "def main() -> None:",
        "    a = ['ab', 'cd']",
        "    b = ['ef']",
        "    xs = a + b",
        "    print(xs[0])",
        "    print(xs[2])",
        "    ys = a * 2",
        "    print(ys[1])",
        "    print(ys[3])",
        "",
    ]
)


def _run(tmp_path: Path, name: str, source: str) -> str:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    return got.stdout


def _oracle(source: str) -> str:
    proc = subprocess.run(
        [sys.executable, "-c", source + "\nmain()\n"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def test_concat_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "lc_concat.py", CONCAT) == _oracle(CONCAT)


def test_concat_result_is_a_copy(tmp_path: Path) -> None:
    assert _run(tmp_path, "lc_copy.py", CONCAT_COPY) == _oracle(CONCAT_COPY)


def test_repeat_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "lc_repeat.py", REPEAT) == _oracle(REPEAT)


def test_repeat_result_is_a_copy(tmp_path: Path) -> None:
    assert _run(tmp_path, "lc_rcopy.py", REPEAT_COPY) == _oracle(REPEAT_COPY)


def test_chained_concat_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "lc_chain.py", CHAINED) == _oracle(CHAINED)


def test_str_list_concat_repeat_byte_exact(tmp_path: Path) -> None:
    assert _run(tmp_path, "lc_str.py", STR_LIST) == _oracle(STR_LIST)


def _peak_capped(binary: Path, cap_mb: int) -> int:
    def preexec() -> None:
        cap = cap_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    proc = subprocess.run([str(binary)], capture_output=True, preexec_fn=preexec)
    return proc.returncode


def test_concat_memory_flat_at_scale(tmp_path: Path) -> None:
    # 100k rounds of the issue's reproducing shape: the concat and the
    # repeat both produce a fresh 256-cell list per round. The leaking
    # emission peaked at 449 MB; the counted one holds under 2 MB, so the
    # 20 MB virtual-memory cap fails the regression outright (the process
    # dies in malloc) instead of measuring noise.
    source = "\n".join(
        [
            "def main() -> None:",
            "    total = 0",
            "    for _ in range(100000):",
            "        xs = [1, 2, 3, 4] + [0] * 252",
            "        total += len(xs)",
            "    print(total)",
            "",
        ]
    )
    path = write_case(tmp_path, "lc_scale.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)
    assert _peak_capped(tmp_path / "main", 20) == 0


def test_repeat_variable_operand_memory_flat(tmp_path: Path) -> None:
    # The variable-operand shape: the construction root is not a loop
    # temporary, so the transfer analysis cannot ride the operand chain -
    # the result itself must count.
    source = "\n".join(
        [
            "def main() -> None:",
            "    total = 0",
            "    a = [1, 2, 3, 4]",
            "    for _ in range(100000):",
            "        xs = a * 64",
            "        total += len(xs)",
            "    print(total)",
            "",
        ]
    )
    path = write_case(tmp_path, "lc_vscale.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)
    assert _peak_capped(tmp_path / "main", 20) == 0
