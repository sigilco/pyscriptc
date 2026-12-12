# SPDX-License-Identifier: Apache-2.0
"""Annotated module scalars under a `global` declaration bind the mutation
slot: `count: int = 0` emits the ps_global_set initializer instead of the
constant replay that would inline the value at every read."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case
from tests.test_runtime_divergences import compile_and_run

from pyscriptc.lower import lower_source


def test_annotated_int_global(tmp_path):
    src = "count: int = 0\ndef bump() -> None:\n    global count\n    count = count + 1\nbump()\nbump()\nprint(count)\n"
    out, _, rc = compile_and_run(tmp_path, "glob_ann_int", src)
    assert rc == 0 and out == b"2\n"


def test_annotated_str_global(tmp_path):
    src = 'name: str = "start"\ndef rename() -> None:\n    global name\n    name = "mutated"\nrename()\nprint(name)\n'
    out, _, rc = compile_and_run(tmp_path, "glob_ann_str", src)
    assert rc == 0 and out == b"mutated\n"


def test_annotated_float_global(tmp_path):
    src = "ratio: float = 1.5\ndef scale() -> None:\n    global ratio\n    ratio = ratio * 2.0\nscale()\nprint(ratio)\n"
    out, _, rc = compile_and_run(tmp_path, "glob_ann_float", src)
    assert rc == 0 and out == b"3.0\n"


def test_mutation_visible_across_functions(tmp_path):
    src = (
        "count: int = 0\n"
        "def bump() -> None:\n"
        "    global count\n"
        "    count = count + 1\n"
        "def read_it() -> int:\n"
        "    return count\n"
        "bump()\n"
        "print(read_it())\n"
    )
    out, _, rc = compile_and_run(tmp_path, "glob_cross", src)
    assert rc == 0 and out == b"1\n"


def test_module_container_of_user_class_objects(tmp_path: Path) -> None:
    # Issue #1754: `list[H]` at module scope with H a module class binds
    # through the optimistic pass-ordering resolution, so function bodies
    # read and mutate the registry - the shape web frameworks are built on.
    source = (
        "class Handler:\n"
        "    def __init__(self, path: str) -> None:\n"
        "        self.path = path\n"
        "        self.hits = 0\n"
        "\n"
        "\n"
        "ROUTES: list[Handler] = []\n"
        "TABLE: dict[str, Handler] = {}\n"
        "\n"
        "\n"
        "def register(path: str) -> None:\n"
        "    h = Handler(path)\n"
        "    ROUTES.append(h)\n"
        "    TABLE[path] = h\n"
        "\n"
        "\n"
        "def hit(path: str) -> None:\n"
        "    if path in TABLE:\n"
        "        TABLE[path].hits += 1\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        '    register("/a")\n'
        '    register("/b")\n'
        '    hit("/a")\n'
        '    hit("/a")\n'
        "    total: int = 0\n"
        "    for h in ROUTES:\n"
        "        total += h.hits\n"
        '    print("routes", len(ROUTES), ROUTES[0].path, total)\n'
        '    print("table", TABLE["/b"].path, ROUTES[0] is TABLE["/a"])\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "main"), got.stdout


def test_module_container_annotation_lowers_clean() -> None:
    module = lower_source(
        "class H:\n"
        "    path: str\n"
        "\n"
        "\n"
        "XS: list[H] = []\n"
        "TABLE: dict[str, H] = {}\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    return len(XS) + len(TABLE)\n",
        "case.py",
    )
    assert module["fences"] == []
