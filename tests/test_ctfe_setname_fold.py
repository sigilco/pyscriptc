# SPDX-License-Identifier: Apache-2.0
"""The compile-time `__set_name__` registration fold (issue #1774).

A class-body attribute whose construction is compile-time-visible —
`<attr> = Desc(<constant args>)` with Desc a module-level class defining
the protocol — executes construction and `__set_name__` at compile time,
and registration effects into the module tables bake into the initializer
displays exactly the way the decorator fold's do. The runtime protocol
still fires: the baked writes are idempotent re-writes of the same keys
with the same values, so the post-init state matches CPython byte-exactly
while compile-time state observes the registration.

Anything outside the v1 shape — a body reading its owner parameter,
non-constant constructor arguments, impure methods — keeps the ordinary
runtime lowering, never a worse outcome.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import compile_run, write_case

ZIG = shutil.which("zig") is not None

pytestmark = pytest.mark.skipif(not ZIG, reason="zig not on PATH")


def _oracle(source: str) -> str:
    proc = subprocess.run([sys.executable, "-c", source], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _run(tmp_path: Path, source: str) -> tuple[str, str, int]:
    path = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, path, "probe")
    return got.stdout, got.stderr, got.returncode


def _byte_exact(tmp_path: Path, source: str) -> tuple[str, str, int]:
    stdout, stderr, rc = _run(tmp_path, source)
    assert rc == 0, stderr
    expected = _oracle(source + "\nprobe()\n") + "0\n"
    assert stdout == expected, f"native: {stdout!r} oracle: {expected!r}"
    return stdout, stderr, rc


BASIC = """
REGISTRY: dict[str, str] = {}

class Column:
    def __init__(self, sqltype: str) -> None:
        self.sqltype = sqltype
        self.name = ""

    def __set_name__(self, owner: int, name: str) -> None:
        self.name = name
        REGISTRY[name] = self.sqltype

class Model:
    price = Column("INT")
    label = Column("TEXT")

def probe() -> int:
    print(REGISTRY)
    return 0
"""


def test_the_registration_bakes_byte_exactly(tmp_path: Path) -> None:
    _byte_exact(tmp_path, BASIC)


def test_compile_time_state_carries_the_registration() -> None:
    """The fold itself fires: the table bake happens at compile time, so
    a module that never runs the runtime protocol still prints the
    registration. The discriminator is the compile-time execution path
    itself: the executor answers the protocol's effect."""
    import ast

    from pyscriptc.lower._decfold import fold_class_decorators

    tree = ast.parse(BASIC)
    fold_class_decorators(tree)
    # The initializer display carries the baked entries after the fold.
    init = tree.body[0]
    assert isinstance(init, ast.AnnAssign) and init.value is not None
    baked = ast.unparse(init.value)
    assert "'price': 'INT'" in baked or '"price": "INT"' in baked
    assert "'label': 'TEXT'" in baked or '"label": "TEXT"' in baked


OWNER_READ = """
REGISTRY: dict[str, str] = {}

class Column:
    def __init__(self, sqltype: str) -> None:
        self.sqltype = sqltype
        self.name = ""

    def __set_name__(self, owner: int, name: str) -> None:
        self.name = name
        if owner > 0:
            REGISTRY[name] = self.sqltype

class Model:
    price = Column("INT")

def probe() -> int:
    print("done")
    return 0
"""


def test_an_owner_reading_body_keeps_the_runtime_lowering(tmp_path: Path) -> None:
    """A `__set_name__` that observes its owner parameter cannot fold:
    the compile-time owner token and the runtime class-id int diverge, so
    the fold refuses and the ordinary lowering decides. The compile still
    succeeds — the refusal is silent, never worse."""
    import ast

    from pyscriptc.lower._decfold import fold_class_decorators

    tree = ast.parse(OWNER_READ)
    fold_class_decorators(tree)
    init = tree.body[0]
    assert isinstance(init, ast.AnnAssign) and init.value is not None
    baked = ast.unparse(init.value)
    assert "price" not in baked


NONCONST_ARG = """
REGISTRY: dict[str, str] = {}

def kind() -> str:
    return "INT"

class Column:
    def __init__(self, sqltype: str) -> None:
        self.sqltype = sqltype
        self.name = ""

    def __set_name__(self, owner: int, name: str) -> None:
        self.name = name
        REGISTRY[name] = self.sqltype

class Model:
    price = Column(kind())

def probe() -> int:
    print("done")
    return 0
"""


def test_a_nonconstant_constructor_argument_refuses() -> None:
    """Construction is compile-time-visible only when every argument is a
    compile-time constant; a computed argument keeps the runtime path."""
    import ast

    from pyscriptc.lower._decfold import fold_class_decorators

    tree = ast.parse(NONCONST_ARG)
    fold_class_decorators(tree)
    init = tree.body[0]
    assert isinstance(init, ast.AnnAssign) and init.value is not None
    baked = ast.unparse(init.value)
    assert "price" not in baked


TWO_TABLES = """
FIELDS: dict[str, str] = {}
KINDS: dict[str, str] = {}

class Column:
    def __init__(self, sqltype: str) -> None:
        self.sqltype = sqltype
        self.name = ""

    def __set_name__(self, owner: int, name: str) -> None:
        self.name = name
        FIELDS[name] = self.sqltype
        KINDS[name] = "column"

class Model:
    price = Column("INT")

def probe() -> int:
    print(FIELDS)
    print(KINDS)
    return 0
"""


def test_writes_into_two_tables_both_bake(tmp_path: Path) -> None:
    _byte_exact(tmp_path, TWO_TABLES)
