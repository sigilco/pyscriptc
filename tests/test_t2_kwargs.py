"""T2-4: `**kwargs` normalization.

A `**kwargs: T` parameter lowers as a trailing `dict[str, T]` param on the
signature (mirroring `*args: T` -> `list[T]`); call sites bind leftover named
keywords into a dict literal in declaration order, so `kwargs` behaves as a
plain dict in the body (`in`, `[]`, `.get`, iteration over keys).

A dynamic `f(**d)` call-site unpack lowers through runtime binding: the key
set is unknown statically, so the emitted program scans the spread keys in
insertion order, fills the matching parameter slots, catches duplicates, packs
unknown names into a `**kwargs` dict when the callee declares one, and raises
the CPython `TypeError` forms for unknown or missing bindings.

Starred positional operands with a static length lower: `f(*[1, 2])` and
`f(*(1, 2))` expand into the known signature positionally, so arity errors are
the ordinary PS1003 count checks. A runtime-length list operand (a bound list
name, a call result) binds the static table at run time: the spread evaluates
once, a length check answers TypeError, and each covered parameter reads its
element at a static index.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source
from pyscriptc.tirserde import dict_to_node, dict_to_type


def _entry(mod: dict) -> dict | None:
    return next((fn for fn in mod["functions"] if fn["name"] == mod["entry"]), None)


def test_kwargs_param_appends_a_dict_param() -> None:
    mod = lower_source(
        """
def probe(a: int, **kwargs: int) -> int:
    return a
"""
    )
    assert mod["fences"] == []
    entry = _entry(mod)
    assert entry is not None
    params = entry["params"]
    packed = params[-1]
    typ = dict_to_type(packed["type"])
    assert packed["name"] == "kwargs" and packed.get("kwarg") is True
    assert typ.kind == "dict" and typ.key.kind == "str" and typ.value.kind == "int"


def test_call_site_binds_leftover_keywords_in_declaration_order() -> None:
    mod = lower_source(
        """
def probe(a: int, **kwargs: int) -> int:
    return a
def run() -> int:
    return probe(1, x=2, y=3)
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    packed = call.args[-1]
    assert packed.kind == "dict"
    assert [pair.key.svalue for pair in packed.pairs] == ["x", "y"]
    assert [pair.value.svalue for pair in packed.pairs] == ["2", "3"]


def test_keyword_matching_a_declared_param_does_not_pack() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int, **kwargs: int) -> int:
    return a + b
def run() -> int:
    return probe(b=2, a=1, c=3)
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    assert [arg.svalue for arg in call.args[:2]] == ["1", "2"]
    packed = call.args[-1]
    assert [pair.key.svalue for pair in packed.pairs] == ["c"]


def test_empty_kwargs_packs_an_empty_dict() -> None:
    mod = lower_source(
        """
def probe(a: int, **kwargs: int) -> int:
    return a
def run() -> int:
    return probe(1)
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    packed = call.args[-1]
    assert packed.kind == "dict"
    assert packed.pairs == []
    assert packed.type.kind == "dict" and packed.type.key.kind == "str" and packed.type.value.kind == "int"


def test_kwargs_and_varargs_pack_together() -> None:
    mod = lower_source(
        """
def probe(a: int, *xs: int, **kwargs: int) -> int:
    return a
def run() -> int:
    return probe(1, 2, 3, x=4)
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    assert call.args[1].kind == "list"
    assert call.args[2].kind == "dict"


def test_starred_list_display_fills_the_known_signature() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int) -> int:
    return a + b
def run() -> int:
    return probe(*[1, 2])
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    assert [arg.kind for arg in call.args] == ["const", "const"]


def test_starred_tuple_display_fills_the_known_signature() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int) -> int:
    return a + b
def run() -> int:
    return probe(*(1, 2))
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    assert [arg.kind for arg in call.args] == ["const", "const"]


def test_starred_runtime_length_operand_lowers() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int) -> int:
    return a + b
def run() -> int:
    xs: list[int] = [1, 2]
    return probe(*xs)
"""
    )
    assert mod["fences"] == []


def test_starred_runtime_length_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "starsplat.py",
        "\n".join(
            [
                "def probe(a: int, b: int, c: int) -> int:",
                "    return a * 100 + b * 10 + c",
                "def f() -> int:",
                "    xs: list[int] = [1, 2, 3]",
                "    total = probe(*xs)",
                "    ys: list[int] = [2, 3]",
                "    return total + probe(1, *ys)",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "f")
    assert got.stdout == oracle(path, "f")


def test_starred_spread_over_defaults_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "stdef.py",
        """
def probe(a: int, b: int = 5) -> int:
    return a + b


def f() -> int:
    xs: list[int] = [1, 2]
    ys: list[int] = [1]
    print(probe(*xs))
    print(probe(*ys))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "f")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f")


def test_starred_spread_over_defaults_errors_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "stdefe.py",
        """
def probe(a: int, b: int = 5) -> int:
    return a + b


def f() -> int:
    short: list[int] = []
    long: list[int] = [1, 2, 3]
    try:
        probe(*short)
    except TypeError:
        print("short")
    try:
        probe(*long)
    except TypeError:
        print("long")
    return 0
""",
    )
    got = compile_run(tmp_path, path, "f")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f")


def test_starred_spread_into_varargs_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "stvar.py",
        """
def probe(a: int, *rest: int) -> int:
    total = a
    for r in rest:
        total += r
    return total


def f() -> int:
    one: list[int] = [5]
    four: list[int] = [1, 2, 3, 4]
    print(probe(*one))
    print(probe(*four))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "f")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f")


def test_starred_spread_element_type_mismatch_fences() -> None:
    mod = lower_source(
        """
def probe(a: int, b: str) -> int:
    return a
def run() -> int:
    xs: list[int] = [1, 2]
    return probe(*xs)
"""
    )
    fences = [fence for fn in mod["functions"] for fence in fn.get("fences", [])]
    assert "PS1003" in {fence["code"] for fence in mod["fences"] + fences}


def test_starred_display_arity_mismatch_is_a_count_error() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int) -> int:
    return a + b
def run() -> int:
    return probe(*[1, 2, 3])
"""
    )
    fences = [fence for fn in mod["functions"] for fence in fn.get("fences", [])]
    assert "PS1003" in {fence["code"] for fence in mod["fences"] + fences}


def test_starred_display_mixed_with_positional_lowers() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int, c: int) -> int:
    return a + b + c
def run() -> int:
    return probe(1, *[2, 3])
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    assert [arg.kind for arg in call.args] == ["const", "const", "const"]


def test_starred_display_into_varargs_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "starcall.py",
        "\n".join(
            [
                "def probe(a: int, *rest: int) -> int:",
                "    total = a",
                "    for x in rest:",
                "        total += x",
                "    return total",
                "def f() -> int:",
                "    return probe(*[1, 2, 3])",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "f")
    assert got.stdout == oracle(path, "f")


def test_kwdisplay_display_forwards_as_keywords() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int) -> int:
    return a + b
def run() -> int:
    return probe(**{"a": 1, "b": 2})
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    assert [arg.kind for arg in call.args] == ["const", "const"]


def test_kwdisplay_runtime_operand_lowers_through_runtime_binding() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int) -> int:
    return a + b
def run() -> int:
    d: dict[str, int] = {"a": 1, "b": 2}
    return probe(**d)
"""
    )
    assert mod["fences"] == []
    assert all(not fn.get("fences") for fn in mod["functions"])
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    whiles = [stmt for stmt in run["body"] if stmt["kind"] == "while"]
    assert len(whiles) == 1


def test_kwdisplay_into_kwargs_param_packs_the_remainder() -> None:
    mod = lower_source(
        """
def probe(a: int, **rest: int) -> int:
    return a + len(rest)
def run() -> int:
    return probe(**{"a": 1, "z": 2, "w": 3})
"""
    )
    assert mod["fences"] == []
    run = next(fn for fn in mod["functions"] if fn["name"] == "run")
    call = dict_to_node(run["body"][-1]).value
    assert call.args[1].kind == "dict"
    assert [pair.key.svalue for pair in call.args[1].pairs] == ["z", "w"]


def test_kwdisplay_non_str_key_stays_fenced() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int) -> int:
    return a + b
def run() -> int:
    return probe(**{1: 1, "b": 2})
"""
    )
    fences = [fence for fn in mod["functions"] for fence in fn.get("fences", [])]
    assert "PS2002" in {fence["code"] for fence in mod["fences"] + fences}


def test_starstar_unpack_into_kwargs_param_lowers() -> None:
    mod = lower_source(
        """
def probe(**kwargs: int) -> int:
    return len(kwargs)
def run() -> int:
    d: dict[str, int] = {"x": 1}
    return probe(**d)
"""
    )
    assert mod["fences"] == []
    assert all(not fn.get("fences") for fn in mod["functions"])


def test_runtime_dict_splat_matches_cpython_for_plain_and_kwarg_signatures(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "dictsplat.py",
        "\n".join(
            [
                "def plain(a: int, b: int = 4) -> int:",
                "    return a * 10 + b",
                "",
                "def gather(a: int, *xs: int, c: int = 5, **kw: int) -> int:",
                "    total = a + c",
                "    for x in xs:",
                "        total += x",
                "    for key in kw:",
                "        total += kw[key]",
                "    return total",
                "",
                "def run() -> int:",
                '    first: dict[str, int] = {"a": 2, "b": 3}',
                '    second: dict[str, int] = {"b": 7}',
                '    rest: dict[str, int] = {"c": 8, "x": 9}',
                "    return plain(**first) * 10000 + plain(1, **second) * 100 + gather(1, 2, 3, **rest)",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


def test_runtime_dict_splat_preserves_argument_evaluation_order(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "dictsplat_order.py",
        "\n".join(
            [
                "def mark(name: str, value: int) -> int:",
                "    print(name)",
                "    return value",
                "",
                "def probe(a: int, b: int = 0, c: int = 0) -> int:",
                "    return a + b + c",
                "",
                "def run() -> int:",
                "    return probe(mark('pos', 1), c=mark('kw', 2), **{'b': mark('spread', 4)})",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


def test_runtime_dict_splat_boxes_values_for_optional_parameters(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "dictsplat_optional.py",
        "\n".join(
            [
                "def probe(a: int | None, b: int | None = None) -> int:",
                "    if a is None:",
                "        return 0",
                "    if b is None:",
                "        return a",
                "    return a + b",
                "",
                "def run() -> int:",
                '    both: dict[str, int] = {"a": 2, "b": 3}',
                '    one: dict[str, int] = {"a": 4}',
                "    return probe(**both) * 100 + probe(**one)",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


def test_runtime_dict_splat_unknown_key_raises_typeerror(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "dictsplat_unknown.py",
        "\n".join(
            [
                "def probe(a: int) -> int:",
                "    return a",
                "",
                "def run() -> int:",
                '    d: dict[str, int] = {"a": 1, "z": 2}',
                "    return probe(**d)",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 1
    assert "TypeError: probe() got an unexpected keyword argument 'z'" in got.stderr


def test_runtime_dict_splat_duplicate_and_missing_raise_typeerror(tmp_path: Path) -> None:
    duplicate = write_case(
        tmp_path,
        "dictsplat_duplicate.py",
        "\n".join(
            [
                "def probe(a: int) -> int:",
                "    return a",
                "",
                "def run() -> int:",
                '    d: dict[str, int] = {"a": 2}',
                "    return probe(1, **d)",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, duplicate, "run")
    assert got.returncode == 1
    assert "TypeError: probe() got multiple values for argument 'a'" in got.stderr

    missing = write_case(
        tmp_path,
        "dictsplat_missing.py",
        "\n".join(
            [
                "def probe(a: int, b: int) -> int:",
                "    return a + b",
                "",
                "def run() -> int:",
                '    d: dict[str, int] = {"a": 2}',
                "    return probe(**d)",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, missing, "run")
    assert got.returncode == 1
    assert "TypeError: probe() missing 1 required positional argument: 'b'" in got.stderr


def test_runtime_dict_splat_rejects_a_mismatched_value_type() -> None:
    mod = lower_source(
        """
def probe(a: str) -> str:
    return a
def run() -> str:
    d: dict[str, int] = {"a": 1}
    return probe(**d)
"""
    )
    fences = [fence for fn in mod["functions"] for fence in fn.get("fences", [])]
    assert any(
        fence["code"] == "PS1003" and "keyword spread values" in fence["message"] for fence in mod["fences"] + fences
    )


def test_unannotated_kwargs_keeps_the_parameter_form_fence() -> None:
    mod = lower_source(
        """
def probe(**kwargs) -> int:
    return 0
"""
    )
    assert any(fence["code"] == "PS1202" for fence in mod["fences"])


def test_kwargs_bool_values_fence() -> None:
    mod = lower_source(
        """
def probe(**kwargs: bool) -> int:
    return 0
"""
    )
    assert any(fence["code"] == "PS2002" for fence in mod["fences"])


def test_extra_positional_without_vararg_fences() -> None:
    mod = lower_source(
        """
def probe(a: int, **kwargs: int) -> int:
    return a
def run() -> int:
    return probe(1, 2)
"""
    )
    run = next((fn for fn in mod["functions"] if fn["name"] == "run"), None)
    fences = (run or {}).get("fences", []) + mod["fences"]
    assert any(fence["code"] == "PS1003" for fence in fences)


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_kwargs_capture_iteration_membership_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "kwargs.py",
        "\n".join(
            [
                "def total(a: int, **kwargs: int) -> int:",
                "    acc: int = a",
                "    for key in kwargs:",
                "        acc = acc + kwargs[key]",
                '    if "x" in kwargs:',
                "        acc = acc + 100",
                '    if "nope" in kwargs:',
                "        return 0",
                '    return acc + kwargs.get("missing", 7)',
                "def run() -> int:",
                "    return total(1, x=2, y=3) + total(5)",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_kwargs_with_varargs_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "kwvar.py",
        "\n".join(
            [
                "def gather(a: int, *xs: int, **kwargs: int) -> int:",
                "    acc: int = a",
                "    for v in xs:",
                "        acc = acc + v",
                "    for key in kwargs:",
                "        acc = acc + kwargs[key]",
                "    return acc",
                "def run() -> int:",
                "    return gather(1, 2, 3, x=4, y=5) + gather(9)",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


def test_starred_tuple_spread_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "stup.py",
        """
def probe(a: int, b: int) -> int:
    return a * 10 + b


def f() -> int:
    print(probe(*(1, 2)))
    t: tuple[int, int] = (3, 4)
    print(probe(*t))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "f")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f")


def test_starred_tuple_spread_wrong_arity_fences() -> None:
    mod = lower_source(
        """
def probe(a: int, b: int) -> int:
    return a + b
def run() -> int:
    t: tuple[int, int, int] = (1, 2, 3)
    return probe(*t)
"""
    )
    fences = [fence for fn in mod["functions"] for fence in fn.get("fences", [])]
    assert "PS1003" in {fence["code"] for fence in mod["fences"] + fences}
