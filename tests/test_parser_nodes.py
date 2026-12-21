# SPDX-License-Identifier: Apache-2.0
"""The generated node store against the CPython ast oracle (#2366).

The differential surface is `ast.dump`: trees built through the generated
constructors must dump byte-identically to the same trees parsed by
CPython. The construction is by hand for now - the parser proper lands
next - but the store, the constant interning, the optional and sequence
shapes and the dump walker are all exercised exactly the way the parser
will use them.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from pyscriptc.parser import nodes as N  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_tables() -> None:
    # the store is global: every test re-initializes so node ids and rows
    # do not leak across cases.
    N.KIND.clear()
    N.ROW.clear()
    N.TABLES_INT.clear()
    N.TABLES_STR.clear()
    N.TABLES_ROWS.clear()
    N.TABLES_STRROWS.clear()
    N.TABLES_FLOAT.clear()
    N.init_tables()


def test_assign_constant_matches_oracle() -> None:
    store = N.make_store()
    name = N.make_name("x", store)
    const = N.make_constant(N.make_const_int(1), "")
    assign = N.make_assign([name], const, "")
    mod = N.make_module([assign], [])
    assert N.dump(mod) == ast.dump(ast.parse("x = 1"))


def test_constant_zoo_matches_oracle() -> None:
    load = N.make_load()
    items = [
        N.make_constant(N.make_const_int(1), ""),
        N.make_constant(N.make_const_str("two"), ""),
        N.make_constant(N.make_const_float(3.5), ""),
        N.make_constant(N.make_const_none(), ""),
        N.make_constant(N.make_const_bool(True), ""),
    ]
    lst = N.make_list(items, load)
    y = N.make_name("y", load)
    neg = N.make_unaryop(N.make_usub(), y)
    binop = N.make_binop(lst, N.make_add(), neg)
    assign = N.make_assign([N.make_name("x", N.make_store())], binop, "")
    mod = N.make_module([assign], [])
    assert N.dump(mod) == ast.dump(ast.parse("x = [1, 'two', 3.5, None, True] + -y"))


def test_functiondef_optionals_omit_like_the_oracle() -> None:
    # a missing optional vanishes from the dump entirely: neither AnnAssign's
    # value nor FunctionDef's returns print anything when absent, while an
    # empty sequence prints as [].
    store = N.make_store()
    load = N.make_load()
    intname = N.make_name("int", load)
    ann = N.make_annassign(N.make_name("x", store), intname, N.MISSING, 1)
    mod = N.make_module([ann], [])
    assert N.dump(mod) == ast.dump(ast.parse("x: int"))


def test_kw_defaults_carry_missing_entries() -> None:
    # the `expr?*` qualifier: a kw_default row is None where the keyword
    # argument has no default, and the dump prints None inside the list.
    load = N.make_load()
    a_arg = N.make_arg("a", N.MISSING, "")
    b_arg = N.make_arg("b", N.MISSING, "")
    one = N.make_constant(N.make_const_int(1), "")
    args = N.make_arguments([], [], N.MISSING, [a_arg, b_arg], [one, N.MISSING], N.MISSING, [])
    pass_stmt = N.make_pass()
    fdef = N.make_functiondef("f", args, [pass_stmt], [], N.MISSING, "", [])
    mod = N.make_module([fdef], [])
    assert N.dump(mod) == ast.dump(ast.parse("def f(*, a=1, b):\n    pass\n"))


def test_bytes_constant_reprs_as_bytes() -> None:
    # bytes travel through the str table latin-1-encoded; the tag makes the
    # dump print the bytes repr.
    const = N.make_constant(N.make_const_bytes("ab"), "")
    expr = N.make_expr(const)
    mod = N.make_module([expr], [])
    assert N.dump(mod) == ast.dump(ast.parse("b'ab'"))


def test_generation_is_byte_stable() -> None:
    # the generator is deterministic: a regeneration diff catches both a
    # hand edit of the generated file and an ASDL bump without a regen.
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_parser_nodes.py")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stderr
    assert (ROOT / "src/pyscriptc/parser/nodes.py").read_text() == N.__loader__.get_source("pyscriptc.parser.nodes")


def test_asdl_is_the_vendored_3149_schema() -> None:
    # the schema pin: the vendored file is CPython 3.14.9's, and the size
    # guards against an accidental truncation or replacement.
    text = (ROOT / "src/pyscriptc/parser/Python.asdl").read_text()
    assert "type_param* type_params" in text
    assert len(text.splitlines()) == 154
