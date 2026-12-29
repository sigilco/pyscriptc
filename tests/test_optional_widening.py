"""Optional widening and closed scalar/mixed union representation.

`int | None | None` and `None | int` collapse to the same tagged optional as
`int | None`. A scalar or mixed multi-arm union forms the closed tagged union
instead of erasing, and an optional of one composes the optional proof with
the union payload proof.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import oracle, run_cli, write_case

from pyscriptc._irnode import F_TOPT
from pyscriptc.lower import lower_source
from pyscriptc.tirserde import dict_to_type


def _param_type(source: str) -> dict:
    mod = lower_source(source, "case.py")
    assert mod["fences"] == []
    fn = next(f for f in mod["functions"] if f["name"] == "f")
    return fn["params"][0]["type"]


@pytest.mark.parametrize("annotation", ["int | None", "None | int", "int | None | None", "None | int | None"])
def test_pipe_forms_share_one_optional_type(annotation: str) -> None:
    typ = dict_to_type(_param_type(f"def f(x: {annotation}) -> int:\n    return 1\n"))
    assert typ.flags & F_TOPT
    assert typ.name == "opt_int"
    assert typ.elem.kind == "int"


def test_optional_inside_list_annotation() -> None:
    typ = dict_to_type(_param_type("def f(xs: list[int | None]) -> int:\n    return len(xs)\n"))
    assert typ.kind == "list"
    assert typ.elem.flags & F_TOPT and typ.elem.elem.kind == "int"


def test_boolop_join_of_two_optionals_is_optional() -> None:
    mod = lower_source(
        "def f(a: int | None, b: int | None) -> int | None:\n    return a or b\n",
        "case.py",
    )
    assert mod["fences"] == []


@pytest.mark.parametrize("annotation", ["int | str | None", "None | int | str", "Union[int, str, None]"])
def test_optional_multi_arm_union_composes_the_two_tags(annotation: str) -> None:
    source = f"from typing import Union\n\ndef f(x: {annotation}) -> int:\n    return 1\n"
    mod = lower_source(source, "case.py")
    assert mod["fences"] == []
    fn = next(f for f in mod["functions"] if f["name"] == "f")
    typ = fn["params"][0]["type"]
    assert typ["optional"] is True
    assert typ["elem"]["kind"] == "union"


@pytest.mark.parametrize(("annotation", "count"), [("int | str", 2), ("Union[int, str]", 2), ("int | str | bytes", 3)])
def test_multi_arm_union_forms_the_closed_tagged_type(annotation: str, count: int) -> None:
    source = f"from typing import Union\n\ndef f(x: {annotation}) -> int:\n    return 1\n"
    mod = lower_source(source, "case.py")
    assert mod["fences"] == []
    fn = next(f for f in mod["functions"] if f["name"] == "f")
    typ = fn["params"][0]["type"]
    assert typ["kind"] == "union"
    assert len(typ["arms"]) == count


def test_a_union_admits_its_arms_and_refuses_other_types() -> None:
    source = "def f(x: int | str) -> int:\n    return 1\n\ndef main() -> int:\n    return f(1.5)\n"
    mod = lower_source(source, "case.py")
    assert {fence["code"] for fence in mod["fences"]} == {"PS1003"}
    for value in ("1", "'text'"):
        fits = lower_source(
            f"def f(x: int | str) -> int:\n    return 1\n\ndef main() -> int:\n    return f({value})\n",
            "case.py",
        )
        assert fits["fences"] == []


def test_nested_none_arms_run_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "opt_nested.py",
        "\n".join(
            [
                "def a(x: int | None | None) -> int:",
                "    if x is None:",
                "        return -1",
                "    return x",
                "",
                "def b(x: None | int) -> int:",
                "    if x is not None:",
                "        return x + 1",
                "    return 0",
                "",
                "def probe() -> int:",
                "    return a(None) * 1000 + a(7) * 100 + b(None) * 10 + b(4)",
                "",
            ]
        ),
    )
    out = str(tmp_path / "opt_nested")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "probe", "-o", out)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert got.stdout.strip() == "-295"


def test_inference_derived_optional_dict_values_run_matches_cpython(tmp_path: Path) -> None:
    # The checker's join of a mixed int/None dict literal reaches lowering as
    # a factsbridge type, not an annotation. The optional class it spells must
    # be the registered canonical one - the `__opt_` shape crashed emission
    # with a bare KeyError because nothing ever declared it.
    path = write_case(
        tmp_path,
        "opt_infer_dict.py",
        "\n".join(
            [
                "def probe() -> int:",
                '    d = {"a": 1, "b": None}',
                "    total = 0",
                '    if d["a"] is not None:',
                "        total += 100",
                '    if d["b"] is None:',
                "        total += 10",
                '    e = {"x": 2}',
                '    if e["x"] is not None:',
                "        total += 1",
                "    return total",
                "",
            ]
        ),
    )
    out = str(tmp_path / "opt_infer_dict")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "probe", "-o", out)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert got.stdout.strip() == "111"
