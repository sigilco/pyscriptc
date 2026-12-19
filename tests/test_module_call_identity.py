"""Module-scope annotated call results keep their object identity (issue #2318).

An annotated module-scope assignment whose value is runtime work producing a
mutable container — `ys: list[int] = sorted(xs)`, the copy.copy spelling —
must evaluate once and bind one object. Before the fix the value constant-
stored, so every read re-ran the call: mutations landed on throwaway copies,
`len(ys)` re-evaluated against the inputs, and the binding never existed in
the entry IR. `module_needs_slot` now answers the container-type shape, so
the binding takes the global slot exactly like a container literal (#512).
"""

from __future__ import annotations

from pathlib import Path

from tests.test_e1_del import oracle_script
from tests.test_gates import run_cli, write_case

SORTED_SCRIPT = """xs: list[int] = [3, 1, 2]
ys: list[int] = sorted(xs)
ys.append(4)
print(len(ys), ys[3])
xs.append(9)
print(len(xs), len(ys))
"""

COPY_SCRIPT = """import copy

xs: list[int] = [1, 2, 3]
ys: list[int] = copy.copy(xs)
ys.append(4)
print(len(ys), ys[3])
xs[0] = 99
print(ys[0], xs[0])
"""

UNANNOTATED_SCRIPT = """xs: list[int] = [3, 1, 2]
ys = sorted(xs)
ys.append(4)
print(len(ys), ys[3])
"""

ORDER_SCRIPT = """xs: list[int] = [3, 1, 2]
print("before")
ys: list[int] = sorted(xs)
print("after", ys)
"""

DICT_SCRIPT = """import copy

d: dict[str, int] = {"a": 1}
e: dict[str, int] = copy.copy(d)
e["b"] = 2
print(len(e), len(d), sorted(e))
"""


def _run(tmp_path: Path, name: str, source: str) -> tuple[str, str]:
    path = write_case(tmp_path, name + ".py", source)
    got = run_cli("compile", str(path), "--skip-check", "--emit", "bin", "-o", str(tmp_path / name), "--run")
    assert got.returncode == 0, got.stderr
    return got.stdout, oracle_script(path)


def test_annotated_sorted_binds_one_object(tmp_path: Path) -> None:
    got, want = _run(tmp_path, "sorted_bind", SORTED_SCRIPT)
    assert got == want == "4 4\n4 4\n"


def test_annotated_copy_binds_one_object(tmp_path: Path) -> None:
    got, want = _run(tmp_path, "copy_bind", COPY_SCRIPT)
    assert got == want == "4 4\n1 99\n"


def test_unannotated_spelling_unchanged(tmp_path: Path) -> None:
    got, want = _run(tmp_path, "plain_bind", UNANNOTATED_SCRIPT)
    assert got == want == "4 4\n"


def test_module_order_matches_cpython(tmp_path: Path) -> None:
    got, want = _run(tmp_path, "order_bind", ORDER_SCRIPT)
    assert got == want == "before\nafter [1, 2, 3]\n"


def test_annotated_dict_copy_binds_one_object(tmp_path: Path) -> None:
    got, want = _run(tmp_path, "dict_bind", DICT_SCRIPT)
    assert got == want == "2 1 ['a', 'b']\n"
