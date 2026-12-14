"""Discriminated unions: tagged sums over model classes (issue #1677).

A `Cat | Dog` annotation of class arms forms the tagged union type instead of
erasing to the first arm: construction boxes the payload with the arm index,
`isinstance` compiles to the tag test, and narrowing projects the payload out
of the cell typed as the arm inside the taken branch.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_runtime_divergences import compile_and_run

ZIG = shutil.which("zig") is not None

pytestmark = pytest.mark.skipif(not ZIG, reason="zig not on PATH")

HEADER = """
class Cat:
    def __init__(self) -> None:
        self.name: str = "cat"
        self.lives: int = 9

class Dog:
    def __init__(self) -> None:
        self.name: str = "dog"
        self.barks: bool = True

%s
"""


def run_case(tmp_path: Path, name: str, body: str) -> tuple[bytes, bytes, int]:
    return compile_and_run(tmp_path, name, HEADER % body)


def test_union_construction_and_isinstance(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "cons.py",
        "x: Cat | Dog = Cat()\nprint(isinstance(x, Cat))\nprint(isinstance(x, Dog))\n",
    )
    assert got[0] == b"True\nFalse\n"
    assert got[2] == 0


def test_union_narrowing_reads_the_payload(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "narrow.py",
        "def kind(x: Cat | Dog) -> str:\n"
        "    if isinstance(x, Cat):\n"
        "        return x.name + str(x.lives)\n"
        "    return x.name\n"
        "a: Cat | Dog = Cat()\n"
        "b: Cat | Dog = Dog()\n"
        "print(kind(a))\n"
        "print(kind(b))\n",
    )
    assert got[0] == b"cat9\ndog\n"
    assert got[2] == 0


def test_union_boxes_through_calls_and_returns(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "calls.py",
        "def make() -> Cat | Dog:\n"
        "    return Dog()\n"
        "def use(x: Cat | Dog) -> str:\n"
        "    if isinstance(x, Dog):\n"
        "        return x.name\n"
        "    return x.name\n"
        "print(use(make()))\n",
    )
    assert got[0] == b"dog\n"
    assert got[2] == 0


def test_union_rebind_drops_the_proof(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "rebind.py",
        "def f(x: Cat | Dog) -> int:\n"
        "    if isinstance(x, Cat):\n"
        "        x = Dog()\n"
        "        return 1\n"
        "    return 0\n"
        "print(f(Cat()))\n",
    )
    # The rebinding is accepted (an arm always fits the union slot) and the
    # read after it is the union again; the behavior matches CPython.
    assert got[0] == b"1\n"
    assert got[2] == 0


def test_union_arm_order_is_canonical(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "canonical.py",
        "def f(x: Dog | Cat) -> str:\n"
        "    if isinstance(x, Cat):\n"
        "        return 'cat'\n"
        "    return 'dog'\n"
        "def g(x: Cat | Dog) -> str:\n"
        "    return f(x)\n"
        "print(g(Dog()))\n",
    )
    assert got[0] == b"dog\n"
    assert got[2] == 0


def test_scalar_union_still_erases(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "scalar.py",
        "def f(x: int) -> int | str:\n    return x + 1\nprint(f(1))\n",
    )
    assert got[0] == b"2\n"
    assert got[2] == 0


def test_post_if_narrowing_flows_forward(tmp_path: Path) -> None:
    got = run_case(
        tmp_path,
        "flow.py",
        "def f(x: Cat | Dog) -> str:\n"
        "    if not isinstance(x, Cat):\n"
        "        return 'early'\n"
        "    return x.name\n"
        "print(f(Cat()))\n",
    )
    assert got[0] == b"cat\n"
    assert got[2] == 0


JSON_HEADER = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Literal

@dataclass
class Cat:
    kind: Literal["cat"]
    lives: int

@dataclass
class Dog:
    kind: Literal["dog"]
    barks: bool

@dataclass
class Owner:
    name: str
    pet: Cat | Dog
"""


def test_union_field_parses_the_cat_arm(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "uparse_cat.py",
        JSON_HEADER
        + """
o = typed_loads(Owner, '{"name": "ada", "pet": {"kind": "cat", "lives": 9}}')
print(o.name)
pet: Cat | Dog = o.pet
if isinstance(pet, Cat):
    print("cat", pet.lives)
""",
    )
    assert got[0] == b"ada\ncat 9\n"
    assert got[2] == 0


def test_union_field_parses_the_dog_arm(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "uparse_dog.py",
        JSON_HEADER
        + """
o = typed_loads(Owner, '{"name": "ada", "pet": {"kind": "dog", "barks": true}}')
pet: Cat | Dog = o.pet
if isinstance(pet, Dog):
    print("dog", pet.barks)
""",
    )
    assert got[0] == b"dog True\n"
    assert got[2] == 0


def test_union_field_dumps_round_trips(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "udumps.py",
        JSON_HEADER
        + """
o = typed_loads(Owner, '{"name": "ada", "pet": {"kind": "dog", "barks": true}}')
print(typed_dumps(o))
""",
    )
    assert got[0] == b'{"name": "ada", "pet": {"kind": "dog", "barks": true}}\n'
    assert got[2] == 0


def test_union_field_rejects_an_unknown_discriminator(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "ureject.py",
        JSON_HEADER
        + """
o = typed_loads(Owner, '{"name": "ada", "pet": {"kind": "fish", "lives": 9}}')
print("never")
""",
    )
    assert b"never" not in got[0]
    assert got[2] != 0


def test_union_field_rejects_a_missing_discriminator(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "umissing.py",
        JSON_HEADER
        + """
o = typed_loads(Owner, '{"name": "ada", "pet": {"lives": 9}}')
print("never")
""",
    )
    assert b"never" not in got[0]
    assert got[2] != 0


def test_union_field_honors_arm_constraints(tmp_path: Path) -> None:
    got = compile_and_run(
        tmp_path,
        "uconstr.py",
        """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass
from typing import Literal

@dataclass
class Cat:
    kind: Literal["cat"]
    lives: int

@dataclass
class Dog:
    kind: Literal["dog"]
    barks: bool

@dataclass
class Owner:
    name: str
    pet: Cat | Dog

# The dog arm parses, then the cat-only literal would be nonsense: this
# input is a valid dog, which must validate clean (the tag dispatch picks
# the right arm's checks).
o = typed_loads(Owner, '{"name": "ada", "pet": {"kind": "dog", "barks": true}}')
print("valid")
""",
    )
    assert got[0] == b"valid\n"
    assert got[2] == 0
