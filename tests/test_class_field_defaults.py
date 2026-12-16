# SPDX-License-Identifier: Apache-2.0
"""Constant field defaults and `field(default=...)` (issue #444, O2b).

A plain class's `x: T = <constant>` is a class attribute in CPython, and
an instance read falls back to it until the instance writes its own. The
lowered class declares the instance field from the class body's
annotation, seeds the slot with the constant in the `__init__`
(synthesized when the class has no written one), and lets the instance
field shadow the class attribute afterwards.

`dataclasses.field(default=<constant>)` lowers like the bare spelling;
`metadata=` is accepted and dropped. `self.x = ...` writes from any
method prove the field, and a type conflict between the class attribute
and the field fences.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import compile_run, oracle, run_cli, write_case

from pyscriptc.lower import lower_source


def _fences(source: str) -> list[dict[str, str]]:
    return lower_source(source, "case.py")["fences"]


def _oracle(tmp_path: Path, name: str, source: str) -> None:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run"), got.stdout


def test_const_default_seeds_and_shadows(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "seed_shadow.py",
        "\n".join(
            [
                "class C:",
                "    n: int = 5",
                "",
                "    def __init__(self) -> None:",
                "        self.n = self.n + 1",
                "",
                "def run() -> int:",
                "    return C().n * 10 + C.n",
                "",
            ]
        ),
    )


def test_method_write_proves_the_const_field(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "method_write.py",
        "\n".join(
            [
                "class C:",
                "    n: int = 5",
                "",
                "    def bump(self) -> int:",
                "        self.n = self.n + 1",
                "        return self.n",
                "",
                "def run() -> int:",
                "    return C().bump() * 10 + C.n",
                "",
            ]
        ),
    )


def test_seeding_init_is_synthesized_when_absent(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "synth_init.py",
        "\n".join(
            [
                "class C:",
                "    n: int = 5",
                "",
                "    def get(self) -> int:",
                "        self.n = self.n + 1",
                "        return self.n",
                "",
                "def run() -> int:",
                "    return C().get() + C().get()",
                "",
            ]
        ),
    )


def test_defaults_declared_in_any_order(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "any_order.py",
        "\n".join(
            [
                "class C:",
                "    late: int",
                "    early: int = 3",
                "",
                "    def __init__(self) -> None:",
                "        self.late = self.early * 2",
                "",
                "def run() -> int:",
                "    return C().late + C.early",
                "",
            ]
        ),
    )


def test_const_default_inherited_and_shadowed(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "inherited.py",
        "\n".join(
            [
                "class Base:",
                "    n: int = 1",
                "",
                "",
                "class Sub(Base):",
                "    def __init__(self) -> None:",
                "        self.n = 5",
                "",
                "def run() -> int:",
                "    return Sub().n * 10 + Base.n",
                "",
            ]
        ),
    )


def test_field_default_keyword_lower(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "field_default.py",
        "\n".join(
            [
                "from dataclasses import dataclass, field",
                "",
                "",
                "@dataclass",
                "class C:",
                "    a: int = field(default=7)",
                "    b: str = field(default='hi')",
                "    plain: float = 1.5",
                "",
                "def run() -> int:",
                "    c: C = C()",
                "    return c.a + len(c.b) + int(c.plain) + C(3).a",
                "",
            ]
        ),
    )


def test_field_metadata_keyword_is_dropped(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "field_metadata.py",
        "\n".join(
            [
                "from dataclasses import dataclass, field",
                "",
                "",
                "@dataclass",
                "class C:",
                "    a: int = field(default=2, metadata={'fmt': 'hex'})",
                "",
                "def run() -> int:",
                "    return C().a",
                "",
            ]
        ),
    )


def test_field_default_mixed_with_factory(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "field_mix.py",
        "\n".join(
            [
                "from dataclasses import dataclass, field",
                "",
                "",
                "@dataclass",
                "class C:",
                "    a: int = field(default=1)",
                "    xs: list[int] = field(default_factory=list)",
                "    b: str = 'x'",
                "",
                "def run() -> int:",
                "    one: C = C()",
                "    one.xs.append(3)",
                "    two: C = C(2, [7], 'y')",
                "    return one.a + two.a + len(two.b) + len(one.xs) + len(two.xs)",
                "",
            ]
        ),
    )


def test_type_conflict_between_const_and_field_fences() -> None:
    fences = _fences("class C:\n    x: int = 1\n    x: str\n\n    def __init__(self) -> None:\n        self.x = 'a'\n")
    assert any(fence["code"] == "PS1003" and "C.x" in fence["message"] for fence in fences)


def test_optional_const_attribute_seeds_the_field(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "optional_const.py",
        "\n".join(
            [
                "class C:",
                "    a: int | None = None",
                "",
                "    def fill(self) -> None:",
                "        self.a = 3",
                "",
                "def run() -> int:",
                "    c: C = C()",
                "    before: int = 0 if c.a is None else c.a",
                "    c.fill()",
                "    after: int = 0 if c.a is None else c.a",
                "    return before + after",
                "",
            ]
        ),
    )


def test_tuple_const_attribute_reads_through_the_class(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "tuple_const.py",
        "\n".join(
            [
                "class C:",
                "    pair: tuple[int, int] = (1, 2)",
                "",
                "def run() -> int:",
                "    c: C = C()",
                "    return C.pair[0] * 10 + C.pair[1] + c.pair[0]",
                "",
            ]
        ),
    )


def test_dataclass_tuple_default_lowers(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "dc_tuple_default.py",
        "\n".join(
            [
                "from dataclasses import dataclass, field",
                "",
                "",
                "@dataclass",
                "class C:",
                "    pair: tuple[int, int] = (1, 2)",
                "    spelled: tuple[int, str] = field(default=(3, 'x'))",
                "",
                "def run() -> int:",
                "    c: C = C()",
                "    return c.pair[0] + c.pair[1] + c.spelled[0] + len(c.spelled[1])",
                "",
            ]
        ),
    )


def test_plain_class_field_call_fences_instead_of_crashing() -> None:
    fences = _fences("from dataclasses import field\n\n\nclass C:\n    a: int = field(default=7)\n")
    assert any(fence["code"] == "PS2002" for fence in fences)


def test_tuple_default_shape_mismatch_fences() -> None:
    fences = _fences(
        "from dataclasses import dataclass\n\n\n@dataclass\nclass C:\n    a: tuple[int, int] = (1, 2, 3)\n"
    )
    assert any(fence["code"] == "PS2002" for fence in fences)


def test_field_default_non_constant_fences() -> None:
    fences = _fences(
        "def make() -> int:\n"
        "    return 1\n"
        "\n"
        "\n"
        "from dataclasses import dataclass, field\n"
        "\n"
        "\n"
        "@dataclass\n"
        "class C:\n"
        "    a: int = field(default=make())\n"
    )
    assert any(fence["code"] == "PS2002" for fence in fences)


def test_field_rejects_both_default_and_factory() -> None:
    fences = _fences(
        "from dataclasses import dataclass, field\n"
        "\n"
        "\n"
        "@dataclass\n"
        "class C:\n"
        "    xs: list[int] = field(default=[], default_factory=list)\n"
    )
    assert any(fence["code"] == "PS2002" for fence in fences)


def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    """The differential probe: the compiled program prints what CPython
    prints (probes/differential/class_field_defaults.py, the AGENTS.md
    rule)."""
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "class_field_defaults.py"
    out = str(tmp_path / "probe.bin")
    got = run_cli("compile", str(probe), "--skip-check", "--run", "--emit", "bin", "-o", out)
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


def test_module_constant_scalar_types_the_field(tmp_path: Path) -> None:
    """`self.limit = LIMIT` where LIMIT is a module constant: the constant's
    own type is the field's type, the same self-evident shape the literal
    arm follows (issue #1890)."""

    _oracle(
        tmp_path,
        "mod_const_scalar.py",
        "\n".join(
            [
                "LIMIT = 42",
                "",
                "class C:",
                "    def __init__(self) -> None:",
                "        self.limit = LIMIT",
                "",
                "def run() -> int:",
                "    return C().limit",
                "",
            ]
        ),
    )


def test_module_constant_dict_types_the_field(tmp_path: Path) -> None:
    """`self.table = TABLE` where TABLE is a dict-literal module constant:
    the field carries the table's type and the methods read through it."""

    _oracle(
        tmp_path,
        "mod_const_dict.py",
        "\n".join(
            [
                'TABLE: dict[str, int] = {"a": 1, "b": 2}',
                "",
                "class C:",
                "    def __init__(self) -> None:",
                "        self.table = TABLE",
                "",
                "    def get(self, k: str) -> int:",
                "        if k in self.table:",
                "            return self.table[k]",
                "        return -1",
                "",
                "def run() -> int:",
                "    return C().get('b') * 100 + C().get('z')",
                "",
            ]
        ),
    )


def test_constructor_call_set_constant_types_the_field(tmp_path: Path) -> None:
    # `DEFAULTS = set([1, 2])` is a constructor call over a literal: the
    # field type is visible at scan time even though the slot itself types
    # in the deferred pass (issue #1890).
    _oracle(
        tmp_path,
        "ctor_set_field.py",
        "\n".join(
            [
                "DEFAULTS = set([1, 2])",
                "",
                "class C:",
                "    def __init__(self) -> None:",
                "        self.mode = DEFAULTS",
                "",
                "    def total(self) -> int:",
                "        n = 0",
                "        for x in self.mode:",
                "            n = n + x",
                "        return n",
                "",
                "def run() -> int:",
                "    return C().total()",
                "",
            ]
        ),
    )


def test_constructor_call_list_constant_types_the_field(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "ctor_list_field.py",
        "\n".join(
            [
                "ORDER = list([3, 1, 2])",
                "",
                "class C:",
                "    def __init__(self) -> None:",
                "        self.order = ORDER",
                "",
                "    def first(self) -> int:",
                "        return self.order[0]",
                "",
                "def run() -> int:",
                "    return C().first()",
                "",
            ]
        ),
    )


def _ctor_type_of(source: str, name: str) -> dict | None:
    """The scan-time constructor derivation a module call assign records."""
    import ast as _ast

    from pyscriptc.lower import Lowerer

    lowerer = Lowerer.__new__(Lowerer)
    lowerer.global_slots = {}
    lowerer._script_line = None
    lowerer._guard_stmts = set()
    statements = _ast.parse(source).body
    # the scan only marks a slot when a definition body reads the name;
    # the harness reads it in run() so every case scans the same way.
    lowerer._scan_module_call_assigns(statements)
    slot = lowerer.global_slots.get(name)
    if slot is None:
        return None
    return slot.get("ctor_type")


def test_constructor_derivation_types_only_the_provable_shapes() -> None:
    provable = "\n".join(
        [
            "ITEMS = set([1, 2])",
            "",
            "def run() -> int:",
            "    return len(ITEMS)",
            "",
        ]
    )
    assert _ctor_type_of(provable, "ITEMS") == {"kind": "list", "elem": {"kind": "int"}, "set": True}


def test_constructor_derivation_refuses_bool_mixed_name_and_empty() -> None:
    for source in [
        "FLAGS = set([True, False])",
        "MIXED = set([1, 'a'])",
        "FLOATS = set([1.5, 2.5])",
        "EMPTY = set([])",
    ]:
        name = source.split(" ")[0]
        case = source + "\n\ndef run() -> int:\n    return len(" + name + ")\n"
        assert _ctor_type_of(case, name) is None, source
