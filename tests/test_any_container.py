"""Tagged Any containers.

`dict[str, Any]` and `list[Any]` annotations compile with the element slot
in the tagged dynamic-value representation: writes box, dynamic uses such as
`print` read the tag, and a concrete read projects through a runtime tag
check. Operations that need one concrete type prove it with `isinstance`;
the compiler does not reinterpret an unknown payload from context.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def _case(tmp_path: Path, name: str, body: list[str]) -> str:
    source = "\n".join(
        ["from typing import Any", "", "def main() -> int:", *[f"    {line}" for line in body], "    return 0", ""]
    )
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    return got.stdout


def test_dict_any_annotated_read(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "any_dict_read.py",
        [
            "d: dict[str, Any] = {}",
            "d['k'] = 7",
            "v: int = d['k']",
            "print(v)",
        ],
    )
    assert out == "7\n0\n"


def test_dict_any_str_roundtrip(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "any_dict_str.py",
        [
            "s: str = 'ok'",
            "dd: dict[str, Any] = {}",
            "dd['s'] = s",
            "word: str = dd['s']",
            "print(word)",
        ],
    )
    assert out == "ok\n0\n"


def test_dict_any_concrete_init(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "any_dict_init.py",
        [
            "d: dict[str, Any] = {'a': 1}",
            "v: int = d['a']",
            "print(v)",
        ],
    )
    assert out == "1\n0\n"


def test_dict_any_heterogeneous_writes_box_soundly(tmp_path: Path) -> None:
    """The #2540 memory-safety repro: mixed writes agree with mixed reads."""
    out = _case(
        tmp_path,
        "any_dict_heterogeneous.py",
        [
            "d: dict[str, Any] = {}",
            "d['a'] = 1",
            "d['b'] = 'xy'",
            "x: Any = d['a']",
            "print(x)",
            "v: int = d['a']",
            "print(v)",
        ],
    )
    assert out == "1\n1\n0\n"


def test_dict_any_boxed_into_dynamic_position(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "any_dict_boxed.py",
        [
            "d: dict[str, Any] = {'a': 1, 'b': 'xy'}",
            "x: Any = d",
            "print(x)",
        ],
    )
    assert out == "{'a': 1, 'b': 'xy'}\n0\n"


def test_dict_any_parameter_accepts_concrete_dict_by_copy(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def get(d: dict[str, Any], k: str) -> int:",
            "    v: int = d[k]",
            "    return v",
            "",
            "def main() -> int:",
            "    d: dict[str, int] = {'n': 4}",
            "    return get(d, 'n')",
            "",
        ]
    )
    path = write_case(tmp_path, "any_dict_concrete_param.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_dict_any_int_key_parameter_copies_without_reinterpreting_the_key(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def get(d: dict[int, Any], k: int) -> int:",
            "    v: int = d[k]",
            "    return v",
            "",
            "def main() -> int:",
            "    d: dict[int, int] = {1: 4}",
            "    return get(d, 1)",
            "",
        ]
    )
    path = write_case(tmp_path, "any_dict_int_key_copy.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_dict_any_optional_return_accepts_concrete_dict_by_copy(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def make() -> dict[str, Any] | None:",
            "    d: dict[str, str] = {'a': 'x'}",
            "    return d",
            "",
            "def main() -> int:",
            "    x = make()",
            "    if x is not None:",
            "        v: str = x['a']",
            "        print(v)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "any_dict_optional_copy.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_dynamic_return_projects_at_the_concrete_assignment(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def read(d: dict[str, Any], key: str) -> Any:",
            "    return d[key]",
            "",
            "def main() -> int:",
            "    row: dict[str, Any] = {'message': 'ok'}",
            "    message: str = read(row, 'message')",
            "    print(message)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "any_dynamic_return_project.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_wrong_arm_raises_type_error(tmp_path: Path) -> None:
    """The runtime tag test never reinterprets one payload arm as another."""
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def read(d: dict[str, Any]) -> Any:",
            "    return d['a']",
            "",
            "def main() -> int:",
            "    d: dict[str, Any] = {}",
            "    d['a'] = 'xy'",
            "    x: int = read(d)",
            "    print(x)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "any_wrong_arm.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 1
    assert got.stderr == "TypeError: dynamic value is not int\n"


def test_list_any_loop(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "any_list_loop.py",
        [
            "xs: list[Any] = [1, 2, 3]",
            "total = 0",
            "for x in xs:",
            "    if isinstance(x, int):",
            "        total = total + x",
            "print(total)",
        ],
    )
    assert out == "6\n0\n"


def test_list_any_append(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "any_list_append.py",
        [
            "xs: list[Any] = []",
            "xs.append(5)",
            "xs.append(6)",
            "v: int = xs[1]",
            "print(v)",
        ],
    )
    assert out == "6\n0\n"


def test_unproven_print_reads_the_dynamic_tag(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def main() -> int:",
            "    d: dict[str, Any] = {}",
            "    d['k'] = 7",
            "    print(d['k'])",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "any_unproven.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_bare_any_erases_to_the_dynamic_value(tmp_path: Path) -> None:
    # Issue #1820: bare `Any` erases to the tagged dynamic value the way
    # `object` does — the pass-through shapes compile end to end, and the
    # operations fence exactly where they fence for `object`.
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def f(x: Any) -> int:",
            "    return 0",
            "",
            "def main() -> int:",
            "    return f(1)",
            "",
        ]
    )
    path = write_case(tmp_path, "any_bare.py", source)
    got = compile_run(tmp_path, path, "main")
    assert "PS1104" not in got.stderr
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == "0"


def test_bare_any_pass_through_byte_exact(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def echo(x: Any) -> Any:",
            "    return x",
            "",
            "def main() -> int:",
            "    v: Any = echo(41)",
            "    if isinstance(v, int):",
            "        print(v + 1)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "any_passthrough.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main"), got.stdout


def test_object_erases_to_the_dynamic_value(tmp_path: Path) -> None:
    """Issue #1226: `object` erases to the tagged dynamic value.

    The value is a runtime cell, so a parameter takes it and passes it on.
    `Any` erases the same way since issue #1820; inside containers its read
    sites project through the same tagged representation since issue #2540.
    """
    source = "\n".join(
        [
            "def f(x: object) -> int:",
            "    return 0",
            "",
            "def main() -> int:",
            "    return f(1)",
            "",
        ]
    )
    path = write_case(tmp_path, "any_object.py", source)
    got = compile_run(tmp_path, path, "main")
    assert "PS1104" not in got.stderr
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == "0"


def test_dict_any_parameter_lowers(tmp_path: Path) -> None:
    """Issue #817: `dict[str, Any]` in a parameter lowers like `Dict[str, Any]`."""
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def get(d: dict[str, Any], k: str) -> int:",
            "    v: int = d[k]",
            "    return v",
            "",
            "def main() -> int:",
            "    d: dict[str, Any] = {'n': 4}",
            "    return get(d, 'n')",
            "",
        ]
    )
    path = write_case(tmp_path, "any_dict_param.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_dict_any_parameter_passes_dynamic_layout_without_copy(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def mutate(d: dict[str, Any]) -> None:",
            "    d['x'] = 3",
            "",
            "def main() -> int:",
            "    d: dict[str, Any] = {}",
            "    mutate(d)",
            "    print(d)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "any_dict_zero_copy.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_dict_any_return_lowers(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def make() -> dict[str, Any]:",
            "    d: dict[str, Any] = {'m': 2}",
            "    return d",
            "",
            "def main() -> int:",
            "    v: int = make()['m']",
            "    return v",
            "",
        ]
    )
    path = write_case(tmp_path, "any_dict_ret.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_dict_any_parameter_unproven_operation_fences(tmp_path: Path) -> None:
    """An arithmetic read with no arm proof keeps its honest operation fence."""
    source = "\n".join(
        [
            "from typing import Any",
            "",
            "def get(d: dict[str, Any], total: int) -> int:",
            "    total = total + d['missing']",
            "    return total",
            "",
            "def main() -> int:",
            "    return get({}, 0)",
            "",
        ]
    )
    path = write_case(tmp_path, "any_dict_param_unproven.py", source)
    got = compile_run(tmp_path, path, "main")
    assert "PS2004" in got.stderr


# Issue #483: the bare container names `list`, `dict` and `set` annotate as the
# container shape with `any` element slots — the same `any` kind the
# `dict[K, Any]`/`list[Any]` spellings carry. A local's slots pin from the
# body's mutations through the accumulated-type inference an unannotated
# `x = []` gets; a read nothing proves keeps its PS1107 fence. `tuple`
# keeps its PS1106 fence: its shape is its arity.


def test_bare_list_accumulates(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "bare_list_acc.py",
        [
            "out: list = []",
            "out.append(1)",
            "out.append(2)",
            "total = 0",
            "for x in out:",
            "    total = total + x",
            "print(total)",
        ],
    )
    assert out == "3\n0\n"


def test_bare_list_bare_decl(tmp_path: Path) -> None:
    # `xs: list` zero-binds like every bare `x: T` decl in the subset
    # (CPython leaves the name unbound instead), so there is no CPython
    # oracle to diff against: assert the compiled run.
    source = "\n".join(
        [
            "def main() -> int:",
            "    xs: list",
            "    xs.append(3)",
            "    xs.append(4)",
            "    print(xs[0] + xs[1])",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "bare_list_decl.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "7\n0\n"


def test_bare_list_concrete_init(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "bare_list_init.py",
        [
            "xs: list = [1, 2]",
            "print(xs[1])",
        ],
    )
    assert out == "2\n0\n"


def test_bare_dict_counter(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "bare_dict_counter.py",
        [
            "words = ['a', 'b', 'a']",
            "seen: dict = {}",
            "for w in words:",
            "    seen[w] = seen.get(w, 0) + 1",
            "v: int = seen['a']",
            "print(v)",
        ],
    )
    assert out == "2\n0\n"


def test_bare_dict_int_key(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "bare_dict_intkey.py",
        [
            "d: dict = {}",
            "d[7] = 'x'",
            "v: str = d[7]",
            "print(v)",
        ],
    )
    assert out == "x\n0\n"


def test_bare_set_add(tmp_path: Path) -> None:
    out = _case(
        tmp_path,
        "bare_set_add.py",
        [
            "s: set = set()",
            "s.add(1)",
            "s.add(2)",
            "print(len(s))",
        ],
    )
    assert out == "2\n0\n"


def test_bare_list_return_lowers(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def load(path: str) -> list:",
            "    out: list = []",
            "    out.append(path)",
            "    return out",
            "",
            "def main() -> int:",
            "    v: str = load('a')[0]",
            "    print(v)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "bare_list_ret.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_bare_list_parameter_append(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def grow(xs: list) -> int:",
            "    xs.append(9)",
            "    return len(xs)",
            "",
            "def main() -> int:",
            "    return grow([1])",
            "",
        ]
    )
    path = write_case(tmp_path, "bare_list_param.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_bare_list_unproven_read_fences(tmp_path: Path) -> None:
    """No mutation pins the element: the read keeps its named PS1107 fence."""
    source = "\n".join(
        [
            "def main() -> int:",
            "    out: list = []",
            "    print(out[0])",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "bare_list_unproven.py", source)
    got = compile_run(tmp_path, path, "main")
    assert "PS1107" in got.stderr


def test_bare_list_parameter_unproven_read_fences(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def first(xs: list) -> int:",
            "    return xs[0] + xs[1]",
            "",
            "def main() -> int:",
            "    return first([1])",
            "",
        ]
    )
    path = write_case(tmp_path, "bare_list_param_read.py", source)
    got = compile_run(tmp_path, path, "main")
    assert "PS1107" in got.stderr


def test_bare_tuple_still_fences_ps1106(tmp_path: Path) -> None:
    """A bare `tuple` carries no arity, so its shape is not known."""
    source = "\n".join(
        [
            "def main() -> int:",
            "    t: tuple = ()",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "bare_tuple.py", source)
    got = compile_run(tmp_path, path, "main")
    assert "PS1106" in got.stderr


def test_shared_start_read_never_answers_the_enclosing_type(tmp_path: Path) -> None:
    # Issue #1702: `data["y"] is None` nests the read under the compare at the
    # same start position. Before the span-keyed bridge the position lookup
    # answered the compare's bool for the subscript read, and the bool-typed
    # `is None` comparison constant-folded to a wrong answer in the binary.
    # The read must now either prove its own type or keep the PS1107 fence -
    # never compile to a folded constant.
    source = "\n".join(
        [
            "import json",
            "",
            "def probe(data: dict) -> None:",
            "    if data['y'] is None:",
            "        print('true')",
            "    else:",
            "        print('false')",
            "",
            "def run() -> int:",
            "    value: object = json.loads('{\"y\": null}')",
            "    if isinstance(value, dict):",
            "        probe(value)",
            "    return 0",
            "",
            "run()",
        ]
    )
    path = write_case(tmp_path, "shared_start_read.py", source)
    got = compile_run(tmp_path, path, "run")
    assert "PS1107" in got.stderr


def test_shared_start_read_with_proven_type_byte_matches(tmp_path: Path) -> None:
    # The same nesting against a concretely typed dict: the read proves its
    # own int, the comparison lowers, and the binary byte-matches the oracle.
    source = "\n".join(
        [
            "def probe(data: dict[str, int]) -> None:",
            "    if data['y'] is None:",
            "        print('none')",
            "    else:",
            "        print('some')",
            "",
            "def main() -> int:",
            "    probe({'y': 1})",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "shared_start_proven.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


# Issue #2467: a partially bare nested annotation (`list[list]`, `dict[str,
# list]`) pins its unresolved inner slots through the same accumulated-write
# scan the bare container names get, instead of fencing the unit to the
# island plane. A write that contradicts the annotated shape keeps the
# refusal, and a container nothing proves keeps the PS1107 fence.


def _nested_case(tmp_path: Path, name: str, body: list[str]) -> str:
    source = "\n".join(["def main() -> int:", *[f"    {line}" for line in body], "    return 0", ""])
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert "island plane" not in got.stderr
    return got.stdout


def test_nested_list_list_literal_append_compiles_native(tmp_path: Path) -> None:
    out = _nested_case(
        tmp_path,
        "nested_lit_append.py",
        [
            "a: list[list] = []",
            "a.append([1])",
            "print(a)",
        ],
    )
    assert out == "[[1]]\n0\n"


def test_nested_list_list_named_inner_compiles_native(tmp_path: Path) -> None:
    out = _nested_case(
        tmp_path,
        "nested_named_inner.py",
        [
            "a: list[list] = []",
            "b = [1]",
            "a.append(b)",
            "print(a)",
        ],
    )
    assert out == "[[1]]\n0\n"


def test_nested_list_list_annotated_inner_compiles_native(tmp_path: Path) -> None:
    out = _nested_case(
        tmp_path,
        "nested_ann_inner.py",
        [
            "a: list[list] = []",
            "b: list[int] = [1]",
            "a.append(b)",
            "print(a)",
        ],
    )
    assert out == "[[1]]\n0\n"


def test_nested_dict_str_list_item_writes_compile_native(tmp_path: Path) -> None:
    out = _nested_case(
        tmp_path,
        "nested_dict_values.py",
        [
            "d: dict[str, list] = {}",
            "d['k'] = [1]",
            "print(d)",
        ],
    )
    assert out == "{'k': [1]}\n0\n"


def test_nested_list_list_loop_reads_compile_native(tmp_path: Path) -> None:
    out = _nested_case(
        tmp_path,
        "nested_loop_reads.py",
        [
            "a: list[list] = []",
            "a.append([1, 2])",
            "a.append([3])",
            "total = 0",
            "for inner in a:",
            "    for x in inner:",
            "        total = total + x",
            "print(total)",
        ],
    )
    assert out == "6\n0\n"


def test_nested_list_list_contradicting_write_refuses(tmp_path: Path) -> None:
    # Appending an int to a `list[list]` contradicts the annotated shape:
    # the checker bridge refuses the program as the type error it is, and
    # the scan's own positional merge keeps the same contradiction out of
    # the mir lane rather than silently retyping the slot.
    source = "\n".join(
        [
            "def main() -> int:",
            "    a: list[list] = []",
            "    a.append(1)",
            "    print(a)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "nested_contradict.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode != 0


def test_nested_list_list_unproven_read_keeps_the_fence(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    a: list[list] = []",
            "    print(a[0])",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "nested_unproven.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode != 0
    assert "PS" in got.stderr


def test_module_scope_nested_list_list_pins_native(tmp_path: Path) -> None:
    # Issue #2467 at module scope: a half-bare module-global container pins
    # from the writes the module's functions make, so the writer function
    # keeps the native plane instead of islanding.
    source = "\n".join(
        [
            "CACHE: list[list] = []",
            "",
            "def fill() -> None:",
            "    CACHE.append([1])",
            "",
            "def main() -> int:",
            "    fill()",
            "    print(CACHE)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "module_nested_list.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert "island plane" not in got.stderr


def test_module_scope_nested_dict_str_list_pins_native(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "REGISTRY: dict[str, list] = {}",
            "",
            "def fill() -> None:",
            "    REGISTRY['k'] = [1]",
            "",
            "def main() -> int:",
            "    fill()",
            "    print(REGISTRY)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "module_nested_dict.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert "island plane" not in got.stderr
