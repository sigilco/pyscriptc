# SPDX-License-Identifier: Apache-2.0
"""`len` of a compile-time-sized value folds in the constant algebra.

The length of a str/bytes constant is a fact of the value itself — no
function body enters the evaluation — so the fold answers it in every
position the algebra serves: module constants, class-body constant-if,
and the unrolled-loop composition. len of a scalar is a runtime
TypeError, and the fold refuses it so the runtime shape raises exactly
where CPython would; every other call keeps the purity refusal.
"""

from __future__ import annotations

import ast

from pyscriptc.ctfe import MISSING, evaluate_ast
from pyscriptc.lower import lower_source


def _fold(source: str):
    return evaluate_ast(ast.parse(source, mode="eval").body)


def test_len_of_a_str_constant_folds() -> None:
    assert _fold('len("abc")') == 3


def test_len_of_bytes_folds() -> None:
    assert _fold('len(b"ab")') == 2


def test_len_inside_a_comparison_folds() -> None:
    assert _fold('len("ab") > 1') is True


def test_len_of_a_scalar_refuses_so_the_runtime_typeerror_survives() -> None:
    assert _fold("len(5)") is MISSING
    assert _fold("len(True)") is MISSING


def test_keyword_and_multi_arg_spells_refuse() -> None:
    assert _fold('len(x="a")') is MISSING
    assert _fold('len("a", "b")') is MISSING


def test_other_calls_keep_the_purity_refusal() -> None:
    assert _fold('int("3")') is MISSING
    assert _fold('"ab".upper()') is MISSING


def test_class_body_constant_if_folds_through_len() -> None:
    out = lower_source('class C:\n    if len("ab") > 1:\n        X = 1\n', "case.py")
    assert not [f for f in out["fences"] if "If" in f["message"]], out["fences"]
