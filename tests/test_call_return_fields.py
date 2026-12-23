# SPDX-License-Identifier: Apache-2.0
"""Constructor fields typed from a same-module call's return annotation (#1925).

`self.x = make()` where make is a same-module function with an annotated
return types the field with exactly what the callee declares: in the
compile-native subset the return annotation is checked, so the annotation
is the value's type. The module driver scans the module-level return
annotations ahead of the class scan (the signature pass runs after it),
and the constructor field inference consults the table when neither the
class body nor the self-evident shapes type the field. Anything outside
the shape - an imported callee, a method call, a forward reference the
annotation does not resolve this early - keeps the deferred typing.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source


def _fences(source: str) -> list[dict[str, str]]:
    return lower_source(source, "case.py")["fences"]


def _oracle(tmp_path: Path, name: str, source: str) -> None:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run"), got.stdout


def test_scalar_call_return_types_the_field(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "scalar.py",
        "\n".join(
            [
                "def make() -> int:",
                "    return 5",
                "",
                "class Parser:",
                "    def __init__(self) -> None:",
                "        self.x = make()",
                "",
                "    def read(self) -> int:",
                "        return self.x + 1",
                "",
                "def run() -> int:",
                "    return Parser().read()",
                "",
            ]
        ),
    )


def test_call_return_types_the_field_before_the_callee_is_defined(tmp_path: Path) -> None:
    # The scan-time table covers the whole module ahead of the class scan,
    # so the answer does not depend on source ordering.
    _oracle(
        tmp_path,
        "ordered.py",
        "\n".join(
            [
                "class Parser:",
                "    def __init__(self) -> None:",
                "        self.x = make()",
                "",
                "    def read(self) -> int:",
                "        return self.x + 1",
                "",
                "def make() -> int:",
                "    return 5",
                "",
                "def run() -> int:",
                "    return Parser().read()",
                "",
            ]
        ),
    )


def test_container_and_class_call_returns_type_the_field(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "containers.py",
        "\n".join(
            [
                "class Config:",
                "    def __init__(self) -> None:",
                "        self.v = 3",
                "",
                "def make() -> Config:",
                "    return Config()",
                "",
                "def lst() -> list:",
                "    return [1, 2]",
                "",
                "class Parser:",
                "    def __init__(self) -> None:",
                "        self.cfg = make()",
                "        self.items = lst()",
                "",
                "    def read(self) -> int:",
                "        return self.cfg.v + len(self.items)",
                "",
                "def run() -> int:",
                "    return Parser().read()",
                "",
            ]
        ),
    )


def test_method_call_and_imported_callee_gain_no_type() -> None:
    # `self.x = self.make()` is a method call, outside the shape: the field
    # keeps the deferred typing and the read fences exactly as before.
    fences = _fences(
        "\n".join(
            [
                "class Parser:",
                "    def __init__(self) -> None:",
                "        self.x = self.make()",
                "",
                "    def make(self) -> int:",
                "        return 5",
                "",
                "    def read(self) -> int:",
                "        return self.x + 1",
                "",
                "def run() -> int:",
                "    return 1",
                "",
            ]
        )
    )
    assert any("not a field" in fence.get("message", "") for fence in fences)


def test_generator_return_gains_no_scan_time_type() -> None:
    # A generator's runtime answer is the coro frame, not the annotation's
    # iterator type: a field typed from the annotation alone would misread
    # the frame's slots (the probe segfaulted before the exclusion). When
    # no constructor write proves the frame — the field arrives as a
    # parameter here, so nothing proves it — the annotation collapses to
    # the iterator type and the protocol fences exactly as before the
    # narrowing slice (#1925); the provable-write shape the narrowing
    # handles is pinned byte-exact in test_coro_generators. The iterator
    # shell retype renames the type in the fence message - same refusal.
    fences = _fences(
        "\n".join(
            [
                "from collections.abc import Generator",
                "",
                "def gen() -> Generator[int, int, None]:",
                "    x = yield 1",
                "    yield x",
                "",
                "class Parser:",
                "    def __init__(self, g: Generator[int, int, None]) -> None:",
                "        self.fsm = g",
                "",
                "    def feed(self, c: int) -> None:",
                "        self.fsm.send(c)",
                "",
                "def run() -> int:",
                "    return 1",
                "",
            ]
        )
    )
    assert any("send is not a method" in fence.get("message", "") for fence in fences)


def test_async_return_gains_no_scan_time_type() -> None:
    # An async def's call answer is the coroutine frame, not the annotated
    # result type - the same frame/annotation mismatch as the generator.
    fences = _fences(
        "\n".join(
            [
                "async def make() -> int:",
                "    return 5",
                "",
                "class Parser:",
                "    def __init__(self) -> None:",
                "        self.x = make()",
                "",
                "    def read(self) -> int:",
                "        return self.x + 1",
                "",
                "def run() -> int:",
                "    return 1",
                "",
            ]
        )
    )
    assert any("not a field" in fence.get("message", "") for fence in fences)


def test_generic_return_gains_no_scan_time_type() -> None:
    # `make(5)` answers an int but the annotation says T: the instantiation
    # is call-site knowledge the scan-time table cannot see, so the field
    # keeps the deferred typing rather than carrying a type variable no
    # value ever has.
    fences = _fences(
        "\n".join(
            [
                "from typing import TypeVar",
                "",
                'T = TypeVar("T")',
                "",
                "def make(x: T) -> T:",
                "    return x",
                "",
                "class Parser:",
                "    def __init__(self) -> None:",
                "        self.x = make(5)",
                "",
                "    def read(self) -> int:",
                "        return self.x + 1",
                "",
                "def run() -> int:",
                "    return 1",
                "",
            ]
        )
    )
    assert any("not a field" in fence.get("message", "") for fence in fences)
