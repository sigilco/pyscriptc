"""operator: the arithmetic callables lower as the operators they name."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def _oracle(tmp_path: Path, name: str, lines: list[str]) -> None:
    source = "\n".join(
        ["import operator", "", "def run() -> int:", *[f"    {line}" for line in lines], "    return 0", ""]
    )
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


def test_operator_arithmetic(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "arith.py",
        [
            "print(operator.add(2, 3), operator.sub(2, 3), operator.mul(4, 5), operator.neg(7), operator.neg(-2.5))",
            "print(operator.add(1.5, 2.0), operator.sub(1.5, 2), operator.mul(1.5, 2), operator.add('a', 'b'))",
            "print(operator.floordiv(7, 2), operator.floordiv(-7, 2))",
            "print(operator.floordiv(7, -2), operator.floordiv(7.5, 2.0))",
        ],
    )


def test_operator_truediv_and_mod(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "div.py",
        [
            "print(operator.truediv(7, 2), operator.truediv(-7, 2))",
            "print(operator.truediv(1.0, 3.0), operator.truediv(6, 3))",
            "print(operator.mod(7, 3), operator.mod(-7, 3))",
            "print(operator.mod(7, -3), operator.mod(7.5, 2.0), operator.mod(-7.5, 2.0))",
            "try:",
            "    print(operator.truediv(1, 0))",
            "except ZeroDivisionError:",
            "    print('ZeroDivisionError')",
            "try:",
            "    print(operator.mod(1, 0))",
            "except ZeroDivisionError:",
            "    print('ZeroDivisionError')",
            "try:",
            "    print(operator.floordiv(1, 0))",
            "except ZeroDivisionError:",
            "    print('ZeroDivisionError')",
        ],
    )


def test_operator_truth(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "truth.py",
        [
            "print(operator.truth(0), operator.truth(1), operator.truth(-2))",
            "print(operator.truth(0.0), operator.truth(0.5))",
            "print(operator.truth(''), operator.truth('x'))",
            "empty: list[int] = []",
            "full: list[int] = [0]",
            "print(operator.truth(empty), operator.truth(full))",
            "empty_d: dict[str, int] = {}",
            "full_d: dict[str, int] = {'a': 1}",
            "print(operator.truth(empty_d), operator.truth(full_d))",
        ],
    )


def test_operator_boolean_identity_and_contains(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "boolean_helpers.py",
        [
            "print(operator.not_(1), operator.not_(0))",
            "print(operator.is_(True, True), operator.is_(True, False))",
            "print(operator.is_not(True, True), operator.is_not(True, False))",
            "empty: list[int] = []",
            "full: list[int] = [1]",
            "print(operator.contains(empty, 1), operator.contains(full, 1))",
            "print(operator.contains([], 1), operator.contains([1], 1))",
        ],
    )


def test_operator_contains_preserves_argument_order(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "contains_order.py",
        [
            "events: list[str] = []",
            "",
            "def seq() -> list[int]:",
            "    events.append('seq')",
            "    return [1]",
            "",
            "def needle() -> int:",
            "    events.append('needle')",
            "    return 1",
            "",
            "print(operator.contains(seq(), needle()), events)",
        ],
    )


def test_operator_getters_stay_fenced(tmp_path: Path) -> None:
    for name, call in (("itemgetter", "operator.itemgetter(0)"), ("attrgetter", "operator.attrgetter('x')")):
        path = write_case(
            tmp_path, f"{name}.py", f"import operator\n\ndef run() -> int:\n    f = {call}\n    return 0\n"
        )
        got = compile_run(tmp_path, path, "run")
        assert got.returncode != 0
        assert "PS2" in got.stderr
