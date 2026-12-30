# SPDX-License-Identifier: Apache-2.0
"""Closed-world nominal dispatch, Protocol/ABC contracts and properties."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import run_cli

from pyscriptc.lower import lower_source


def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "class_virtual_dispatch.py"
    got = run_cli(
        "compile",
        str(probe),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "class_virtual_dispatch.bin"),
    )
    expected = subprocess.run(
        [sys.executable, str(probe)],
        capture_output=True,
        text=True,
        encoding="latin-1",
        check=False,
    )
    assert (got.returncode, got.stdout, got.stderr) == (
        expected.returncode,
        expected.stdout,
        expected.stderr,
    )


def test_cross_module_subclass_dispatch_uses_the_program_class_table(tmp_path: Path) -> None:
    (tmp_path / "base.py").write_text(
        "class Base:\n    def kind(self) -> str:\n        return 'base'\n",
        encoding="utf-8",
    )
    (tmp_path / "sub.py").write_text(
        "from base import Base\n"
        "class Sub(Base):\n"
        "    def kind(self) -> str:\n"
        "        return 'sub'\n"
        "def make() -> Base:\n"
        "    return Sub()\n",
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text(
        "from base import Base\n"
        "from sub import make\n"
        "def show(b: Base) -> str:\n"
        "    return b.kind()\n"
        "print(show(make()))\n",
        encoding="utf-8",
    )
    got = run_cli(
        "compile",
        str(tmp_path / "main.py"),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "cross.bin"),
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "sub\n"


def test_cross_module_protocol_contract_dispatch(tmp_path: Path) -> None:
    (tmp_path / "contracts.py").write_text(
        "from typing import Protocol\nclass Greeter(Protocol):\n    def greet(self, mark: str = '!') -> str: ...\n",
        encoding="utf-8",
    )
    (tmp_path / "impls.py").write_text(
        "from contracts import Greeter\n"
        "class Impl(Greeter):\n"
        "    def greet(self, mark: str = '!') -> str:\n"
        "        return 'impl' + mark\n"
        "class Alt(Greeter):\n"
        "    def greet(self, mark: str = '!') -> str:\n"
        "        return 'alt' + mark\n"
        "def first() -> Greeter:\n"
        "    return Impl()\n"
        "def second() -> Greeter:\n"
        "    return Alt()\n",
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text(
        "from contracts import Greeter\n"
        "from impls import first, second\n"
        "def run(g: Greeter) -> str:\n"
        "    return g.greet() + '/' + g.greet('?')\n"
        "print(run(first()))\n"
        "print(run(second()))\n",
        encoding="utf-8",
    )
    got = run_cli(
        "compile",
        str(tmp_path / "main.py"),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "crossproto.bin"),
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "impl!/impl?\nalt!/alt?\n"


def test_exact_dispatch_does_not_collapse_past_the_fast_layout_table(tmp_path: Path) -> None:
    parts = [f"class D{i}:\n    pass\n" for i in range(60)]
    parts.extend(
        [
            "class Base:\n    def kind(self) -> str:\n        return 'base'\n",
            "class Sub1(Base):\n    def kind(self) -> str:\n        return 'sub1'\n",
            "class Sub2(Base):\n    def kind(self) -> str:\n        return 'sub2'\n",
            "def show(b: Base) -> str:\n    return b.kind()\nprint(show(Sub2()))\nprint(show(Sub1()))\n",
        ]
    )
    source = tmp_path / "manyclasses.py"
    source.write_text("\n".join(parts), encoding="utf-8")
    got = run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "manyclasses.bin"),
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "sub2\nsub1\n"


def test_incompatible_override_fences_before_dispatch() -> None:
    mod = lower_source(
        "class Base:\n"
        "    def kind(self, x: int) -> str:\n"
        "        return 'base'\n"
        "class Sub(Base):\n"
        "    def kind(self, x: str) -> str:\n"
        "        return 'sub'\n"
        "def take(b: Base) -> str:\n"
        "    return b.kind(1)\n"
        "print(take(Sub()))\n",
        "case.py",
    )
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS2001"
    assert "different signature" in mod["fences"][0]["message"]


def test_protocol_instantiation_fences() -> None:
    mod = lower_source(
        "from typing import Protocol\n"
        "class Greeter(Protocol):\n"
        "    def greet(self) -> str: ...\n"
        "def run() -> int:\n"
        "    x = Greeter()\n"
        "    return 0\n",
        "case.py",
    )
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS2001"
    assert "cannot instantiate protocol Greeter" in mod["fences"][0]["message"]


def test_unimplemented_abstract_instantiation_fences() -> None:
    mod = lower_source(
        "from abc import ABC, abstractmethod\n"
        "class Shape(ABC):\n"
        "    @abstractmethod\n"
        "    def area(self) -> int: ...\n"
        "class Missing(Shape):\n"
        "    pass\n"
        "def run() -> int:\n"
        "    x = Missing()\n"
        "    return 0\n",
        "case.py",
    )
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS2001"
    assert "Shape.area remains abstract" in mod["fences"][0]["message"]


def test_an_unused_abstract_branch_does_not_poison_dispatch() -> None:
    mod = lower_source(
        "from abc import ABC, abstractmethod\n"
        "class Shape(ABC):\n"
        "    @abstractmethod\n"
        "    def area(self) -> int: ...\n"
        "class Missing(Shape):\n"
        "    pass\n"
        "class Square(Shape):\n"
        "    def area(self) -> int:\n"
        "        return 4\n"
        "def measure(s: Shape) -> int:\n"
        "    return s.area()\n"
        "print(measure(Square()))\n",
        "case.py",
    )
    assert mod["fences"] == []


def test_secondary_base_substitution_still_fences() -> None:
    mod = lower_source(
        "class Left:\n"
        "    pass\n"
        "class Right:\n"
        "    pass\n"
        "class Both(Left, Right):\n"
        "    pass\n"
        "def take(r: Right) -> str:\n"
        "    return 'x'\n"
        "print(take(Both()))\n",
        "case.py",
    )
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS1003"


def test_abstract_method_with_a_body_still_blocks_instantiation() -> None:
    mod = lower_source(
        "from abc import ABC, abstractmethod\n"
        "class Shape(ABC):\n"
        "    @abstractmethod\n"
        "    def area(self) -> int:\n"
        "        return 0\n"
        "class Missing(Shape):\n"
        "    pass\n"
        "def run() -> int:\n"
        "    x = Missing()\n"
        "    return 0\n",
        "case.py",
    )
    assert mod["fences"]
    assert "Shape.area remains abstract" in mod["fences"][0]["message"]


def test_abstractmethod_without_abc_does_not_block_instantiation() -> None:
    mod = lower_source(
        "from abc import abstractmethod\n"
        "class Plain:\n"
        "    @abstractmethod\n"
        "    def area(self) -> int: ...\n"
        "def run() -> int:\n"
        "    x = Plain()\n"
        "    return 0\n",
        "case.py",
    )
    assert mod["fences"] == []


def test_inherited_contract_resolves_through_an_intermediate_abstract_class() -> None:
    mod = lower_source(
        "from abc import ABC, abstractmethod\n"
        "class Shape(ABC):\n"
        "    @abstractmethod\n"
        "    def area(self) -> int: ...\n"
        "class Middle(Shape):\n"
        "    pass\n"
        "class Square(Middle):\n"
        "    def area(self) -> int:\n"
        "        return 4\n"
        "def measure(s: Middle) -> int:\n"
        "    return s.area()\n"
        "print(measure(Square()))\n",
        "case.py",
    )
    assert mod["fences"] == []


def test_nominal_subclass_values_fill_optional_union_and_containers(tmp_path: Path) -> None:
    source = tmp_path / "substitute.py"
    source.write_text(
        "class Base:\n"
        "    def kind(self) -> str:\n"
        "        return 'base'\n"
        "class Sub(Base):\n"
        "    def kind(self) -> str:\n"
        "        return 'sub'\n"
        "def optional(x: Base | None) -> str:\n"
        "    if x is None:\n"
        "        return 'none'\n"
        "    return x.kind()\n"
        "def collect(xs: list[Base], table: dict[str, Base]) -> str:\n"
        "    return xs[0].kind() + ',' + xs[1].kind() + ',' + table['x'].kind()\n"
        "typed: list[Base] = []\n"
        "typed.append(Sub())\n"
        "typed.append(Base())\n"
        "table: dict[str, Base] = {'x': Sub()}\n"
        "print(optional(Sub()))\n"
        "print(collect(typed, table))\n"
        "print(collect([Sub(), Base()], {'x': Sub()}))\n",
        encoding="utf-8",
    )
    got = run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "substitute.bin"),
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "sub\nsub,base,sub\nsub,base,sub\n"


def test_method_arguments_cannot_rebind_the_receiver_before_dispatch(tmp_path: Path) -> None:
    source = tmp_path / "methodorder.py"
    source.write_text(
        "from __future__ import annotations\n"
        "class Base:\n"
        "    def pair(self, other: Base) -> str:\n"
        "        return 'base/' + other.mark()\n"
        "    def mark(self) -> str:\n"
        "        return 'base'\n"
        "class Sub(Base):\n"
        "    def pair(self, other: Base) -> str:\n"
        "        return 'sub/' + other.mark()\n"
        "    def mark(self) -> str:\n"
        "        return 'sub'\n"
        "def run() -> str:\n"
        "    x: Base = Base()\n"
        "    return x.pair((x := Sub(), Sub())[1])\n"
        "print(run())\n",
        encoding="utf-8",
    )
    got = run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "methodorder.bin"),
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "base/sub\n"


def test_mistyped_walrus_rebind_still_fences() -> None:
    mod = lower_source(
        "class Base:\n"
        "    pass\n"
        "class Other:\n"
        "    pass\n"
        "def run() -> str:\n"
        "    x: Base = Base()\n"
        "    return str((x := Other()) is not None)\n"
        "print(run())\n",
        "case.py",
    )
    assert mod["fences"]
    assert "walrus value" in mod["fences"][0]["message"]


def test_structural_protocol_methods_and_properties_dispatch(tmp_path: Path) -> None:
    source = tmp_path / "structural.py"
    source.write_text(
        "from typing import Protocol\n"
        "class Greeter(Protocol):\n"
        "    def greet(self, mark: str = '!') -> str: ...\n"
        "class Loose:\n"
        "    def greet(self, mark: str = '!') -> str:\n"
        "        return 'loose' + mark\n"
        "class NamedP(Protocol):\n"
        "    @property\n"
        "    def name(self) -> str: ...\n"
        "class Thing:\n"
        "    @property\n"
        "    def name(self) -> str:\n"
        "        return 'thing'\n"
        "def run(g: Greeter, n: NamedP) -> str:\n"
        "    return g.greet() + '/' + g.greet('?') + '/' + n.name\n"
        "print(run(Loose(), Thing()))\n",
        encoding="utf-8",
    )
    got = run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "structural.bin"),
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "loose!/loose?/thing\n"


def test_structural_protocol_requires_matching_members() -> None:
    mod = lower_source(
        "from typing import Protocol\n"
        "class Greeter(Protocol):\n"
        "    def greet(self, mark: str = '!') -> str: ...\n"
        "class Loose:\n"
        "    def greet(self, mark: int = 0) -> str:\n"
        "        return 'loose'\n"
        "def run(g: Greeter) -> str:\n"
        "    return g.greet()\n"
        "print(run(Loose()))\n",
        "case.py",
    )
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS1003"


def test_structural_protocol_data_attributes_stay_fenced() -> None:
    mod = lower_source(
        "from typing import Protocol\n"
        "class HasX(Protocol):\n"
        "    x: int\n"
        "class Loose:\n"
        "    def __init__(self) -> None:\n"
        "        self.x = 1\n"
        "def run(value: HasX) -> int:\n"
        "    return value.x\n"
        "print(run(Loose()))\n",
        "case.py",
    )
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS1003"


def test_a_contract_with_no_implementor_still_compiles_its_dead_call(tmp_path: Path) -> None:
    case = tmp_path / "case.py"
    case.write_text(
        "from typing import Protocol\n"
        "class P(Protocol):\n"
        "    def f(self) -> str: ...\n"
        "def run(v: P) -> str:\n"
        "    return v.f()\n"
        "def main() -> int:\n"
        "    return 0\n"
        'print("ok")\n',
        encoding="utf-8",
    )
    got = run_cli(
        "compile",
        str(case),
        "--skip-check",
        "--run",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "case.bin"),
    )
    assert got.returncode == 0
    assert got.stdout == "ok\n"


def test_a_kind_changing_override_fences_instead_of_misdispatching() -> None:
    mod = lower_source(
        "class Base:\n"
        "    def f(self) -> str:\n"
        "        return 'base'\n"
        "class Child(Base):\n"
        "    @property\n"
        "    def f(self) -> str:\n"
        "        return 'prop'\n"
        "def run(b: Base) -> str:\n"
        "    return b.f()\n"
        "print(run(Child()))\n",
        "case.py",
    )
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS2001"
    assert "Child" in mod["fences"][0]["message"]

    inverse = lower_source(
        "class Base:\n"
        "    @property\n"
        "    def f(self) -> str:\n"
        "        return 'base'\n"
        "class Child(Base):\n"
        "    def f(self) -> str:\n"
        "        return 'meth'\n"
        "def run(b: Base) -> str:\n"
        "    return b.f\n"
        "print(run(Child()))\n",
        "case.py",
    )
    assert inverse["fences"]
    assert inverse["fences"][0]["code"] == "PS2001"
