"""Implicit union aliases and the str-mixin enum spelling.

PEP 613's implicit form (`Pet = Union[Cat, Dog]`, `Pet = Cat | Dog`)
binds in the annotation namespace like the explicit `: TypeAlias`
spelling, the `Union[...]` typing spelling answers the same tagged sum
the `|` spelling answers, and `class Status(str, Enum)` is the
documented StrEnum mixin. The byte-exact probe is the lane's evidence;
the targeted tests pin the namespace split: value-shaped lookalikes
never bind as aliases.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_n3_small_gaps import run_cli, write_case

from pyscriptc.lower import lower_source
from pyscriptc.mirlower import supported_fn


def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "union_aliases.py"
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


def test_mixed_union_probe_matches_cpython(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "mixed_unions.py"
    out = str(tmp_path / "mixed_unions.bin")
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


def test_value_binop_never_aliases(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "vb.py",
        "a = 1\nb = 2\ny = a | b\n\ndef main() -> int:\n    print(y)\n    return 0\n\nprint(main())\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", str(tmp_path / "vb.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "3\n0\n"


def test_optional_class_union_probe_matches_cpython(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "optional_class_unions.py"
    out = str(tmp_path / "optional_class_unions.bin")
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


def test_optional_scalar_union_compiles_and_narrows(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "scalar_optional.py",
        "def f(x: int | str | None) -> int:\n    if x is None:\n        return 0\n    return 1\nprint(f(None))\n",
    )
    got = run_cli(
        "compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", str(tmp_path / "scalar_optional.bin")
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == "0\n"


def test_union_alias_over_scalar_arms_compiles(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "er.py",
        "from typing import Union\n\n"
        "P = Union[int, str]\n\ndef main() -> int:\n    x: P = 5\n    print(x)\n    return 0\n\nprint(main())\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", str(tmp_path / "er.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "5\n0\n"


def test_mir_lane_admits_the_union_loop_shapes() -> None:
    source = """
def takes(x: int | str) -> int:
    if isinstance(x, int):
        return x
    return len(x)

def probe() -> int:
    total = 0
    for i in range(10):
        total += takes(i)
        y: int | str | None = "abcd"
        if y is not None and isinstance(y, str):
            total += len(y)
        z: list[int] | str = [i]
        if isinstance(z, list):
            z.append(2)
            total += len(z)
    return total
"""
    module = lower_source(source, "union_mir.py")
    assert module["fences"] == []
    supported = {fn["name"] for fn in module["functions"] if supported_fn(fn)}
    assert {"takes", "probe"} <= supported


def test_direct_lane_releases_a_borrowed_union_argument(tmp_path: Path) -> None:
    source = (
        "class Base:\n"
        "    def __repr__(self) -> str:\n"
        '        return "Base"\n\n'
        "def show(x: bool | bytes | float | dict[str, int] | Base) -> str:\n"
        '    return str(x) + "|" + repr(x) + "|" + f"{x}"\n\n'
        "print(show(True))\n"
    )
    path = write_case(tmp_path, "direct_union_argument.py", source)
    ll = tmp_path / "direct_union_argument.ll"
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(ll))
    assert got.returncode == 0, got.stderr
    text = ll.read_text(encoding="utf-8")
    call = text.index("call %ps.str @show(")
    assert "ps_obj_release" in text[call : call + 180]


def test_union_identity_equality_releases_both_projections(tmp_path: Path) -> None:
    source = "class Base:\n    pass\n\ndef same(x: Base | str, y: Base | str) -> bool:\n    return x == y\n"
    path = write_case(tmp_path, "union_identity_equality.py", source)
    ll = tmp_path / "union_identity_equality.ll"
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(ll))
    assert got.returncode == 0, got.stderr
    text = ll.read_text(encoding="utf-8")
    start = text.index("define i1 @same(")
    body = text[start : text.index("\n}", start)]
    assert body.count("call ptr @ps_union_ptr") == 2
    assert body.count("ps_obj_release") == 2


def test_nested_optional_union_tag_read_releases_the_payload(tmp_path: Path) -> None:
    source = (
        "class Cat:\n"
        "    def sound(self) -> str:\n"
        '        return "meow"\n\n'
        "class Dog:\n"
        "    def sound(self) -> str:\n"
        '        return "woof"\n\n'
        "def describe_alias(x: Cat | Dog | None) -> str:\n"
        "    if x is not None:\n"
        "        if isinstance(x, Cat):\n"
        '            return "cat:" + x.sound()\n'
        '        return "dog:" + x.sound()\n'
        '    return "none"\n\n'
        "print(describe_alias(Cat()))\n"
    )
    path = write_case(tmp_path, "nested_optional_union.py", source)
    ll = tmp_path / "nested_optional_union.ll"
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(ll))
    assert got.returncode == 0, got.stderr
    text = ll.read_text(encoding="utf-8")
    start = text.index("define %ps.str @describe_alias(")
    body = text[start : text.index("\n}", start)]
    assert body.count("ps_obj_retain") == body.count("ps_obj_release")


def test_str_mixin_members_answer_as_strs(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "sm.py",
        "from enum import Enum\n\n"
        'class Status(str, Enum):\n    OK = "ok"\n\n'
        "def main() -> int:\n    print(Status.OK.value.upper())\n    return 0\n\nprint(main())\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", str(tmp_path / "sm.bin"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "OK\n0\n"


def test_bare_str_base_still_fences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "bs.py",
        "class Weird(str):\n    pass\n\ndef main() -> int:\n    return 0\n\nprint(main())\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "bs.ll"))
    assert got.returncode == 3
    assert "not lowered" in got.stderr
