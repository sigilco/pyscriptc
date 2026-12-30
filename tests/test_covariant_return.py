"""Nominal subclass substitution and closed-world virtual dispatch.

A slot, parameter or return annotated with a base class accepts a primary-
chain subclass whether or not the subclass adds instance fields: the base
layout is a literal prefix of the object, and method/dunder reads dispatch
on the exact runtime layout. A factory may therefore answer different
subclasses through one base annotation and a base-typed variable may be
reassigned across the hierarchy.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, run_cli, write_case

from pyscriptc.lower import lower_source


def _fences(source: str) -> list[dict[str, str]]:
    return lower_source(source, "case.py")["fences"]


def _fences_of(*parts: str) -> list[dict[str, str]]:
    return _fences("".join(parts))


_FACTORY = (
    "class Base:\n"
    "    def who(self) -> str:\n"
    '        return "base"\n'
    "\n"
    "\n"
    "class Sub(Base):\n"
    "    def who(self) -> str:\n"
    '        return "sub"\n'
    "\n"
    "\n"
    "def make() -> Base:\n"
    "    return Sub()\n"
    "\n"
    "\n"
    "def probe() -> str:\n"
    "    b: Base = make()\n"
    "    return b.who()\n"
)


def test_factory_returning_subclass_lowers_and_answers_the_subclass() -> None:
    module = lower_source(_FACTORY, "case.py")
    assert module["fences"] == []


def test_repro_runs_and_matches_cpython(tmp_path: Path) -> None:
    source = write_case(tmp_path, "cov.py", _FACTORY + "\n\nprint(probe())\n")
    native = run_cli("compile", str(source), "--run", "-o", str(tmp_path / "cov"))
    assert native.returncode == 0, native.stderr
    assert native.stdout == "sub\n"


def test_direct_construction_keeps_the_concrete_slot() -> None:
    module = lower_source(
        "class Sender:\n"
        "    def send(self, msg: str) -> str:\n"
        '        return "sent:" + msg\n'
        "\n"
        "\n"
        "class Logging(Sender):\n"
        "    def send(self, msg: str) -> str:\n"
        '        return "log:" + msg\n'
        "\n"
        "\n"
        "def probe() -> str:\n"
        "    s: Sender = Logging()\n"
        '    return s.send("x")\n',
    )
    assert module["fences"] == []


def test_subclass_with_a_field_substitutes() -> None:
    got = _fences(
        "class Base:\n"
        "    def who(self) -> str:\n"
        '        return "base"\n'
        "\n"
        "\n"
        "class Sub(Base):\n"
        "    extra: int\n"
        "\n"
        "    def __init__(self, extra: int) -> None:\n"
        "        self.extra = extra\n"
        "\n"
        "    def who(self) -> str:\n"
        '        return "sub"\n'
        "\n"
        "\n"
        "def make() -> Base:\n"
        "    return Sub(1)\n",
    )
    assert got == []


def test_two_subclasses_share_the_base_return_annotation() -> None:
    got = _fences(
        "class Base:\n"
        "    def who(self) -> str:\n"
        '        return "base"\n'
        "\n"
        "\n"
        "class Sub(Base):\n"
        "    def who(self) -> str:\n"
        '        return "sub"\n'
        "\n"
        "\n"
        "class Other(Base):\n"
        "    def who(self) -> str:\n"
        '        return "other"\n'
        "\n"
        "\n"
        "def make(flag: bool) -> Base:\n"
        "    if flag:\n"
        "        return Sub()\n"
        "    return Other()\n",
    )
    assert got == []


def test_base_annotated_argument_dispatches_to_the_subclass() -> None:
    got = _fences(
        "class Sender:\n"
        "    def send(self, msg: str) -> str:\n"
        '        return "sent:" + msg\n'
        "\n"
        "\n"
        "class Logging(Sender):\n"
        "    def send(self, msg: str) -> str:\n"
        '        return "log:" + msg\n'
        "\n"
        "\n"
        "def deliver(s: Sender, msg: str) -> str:\n"
        "    return s.send(msg)\n"
        "\n"
        "\n"
        "def probe() -> str:\n"
        '    return deliver(Logging(), "x")\n',
    )
    assert got == []


def test_covariant_compiles_and_runs_against_the_oracle(tmp_path: Path) -> None:
    source = write_case(tmp_path, "cov.py", _FACTORY)
    done = compile_run(tmp_path, source, "probe")
    assert done.returncode == 0, done.stderr + done.stdout
    assert done.stdout == "sub\n"
