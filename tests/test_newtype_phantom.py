# SPDX-License-Identifier: Apache-2.0
"""Zero-cost NewType phantom types: static distinctness, unchanged representation."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_n3_small_gaps import run_cli, write_case


def _lowered_fences(source: str) -> list[tuple[str, str]]:
    import pyscriptc.lower as lower_mod

    mod = lower_mod.lower_source(source, "case.py")
    return [(f["code"], f.get("message", "")) for f in mod["fences"]]


def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "newtype_phantom.py"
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
    assert got.returncode == 0


def test_the_probe_compiles_fully_native(tmp_path: Path) -> None:
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "newtype_phantom.py"
    out = str(tmp_path / "probe.bin")
    got = run_cli("compile", str(probe), "--skip-check", "--run", "--emit", "bin", "-o", out)
    assert got.returncode == 0, got.stderr
    import json

    report = json.loads(Path(out + ".report.json").read_text())
    assert report["planeMap"]["moduleTopLevel"] == "native"
    assert set(report["planeMap"]["functions"].values()) == {"native"}


def test_newtype_values_flow_through_annotations_and_constructors() -> None:
    assert (
        _lowered_fences(
            "from typing import NewType\n"
            "UserId = NewType('UserId', int)\n"
            "def takes(x: UserId) -> UserId:\n"
            "    return x\n"
            "print(takes(UserId(1)))\n"
        )
        == []
    )


def test_a_plain_base_value_does_not_fill_the_phantom_slot() -> None:
    fences = _lowered_fences(
        "from typing import NewType\n"
        "UserId = NewType('UserId', int)\n"
        "def takes(x: UserId) -> UserId:\n"
        "    return x\n"
        "print(takes(1))\n"
    )
    assert any(code == "PS1003" for code, _ in fences)


def test_the_phantom_subtype_fills_the_base_slot() -> None:
    assert (
        _lowered_fences(
            "from typing import NewType\n"
            "UserId = NewType('UserId', int)\n"
            "def takes(x: int) -> int:\n"
            "    return x\n"
            "print(takes(UserId(1)))\n"
        )
        == []
    )


def test_a_chained_newtype_fills_the_parent_slot() -> None:
    assert (
        _lowered_fences(
            "from typing import NewType\n"
            "UserId = NewType('UserId', int)\n"
            "AdminId = NewType('AdminId', UserId)\n"
            "def takes(x: UserId) -> UserId:\n"
            "    return x\n"
            "print(takes(AdminId(UserId(1))))\n"
        )
        == []
    )


def test_a_chain_constructor_refuses_a_plain_base_value() -> None:
    fences = _lowered_fences(
        "from typing import NewType\n"
        "UserId = NewType('UserId', int)\n"
        "AdminId = NewType('AdminId', UserId)\n"
        "print(AdminId(1))\n"
    )
    assert any(code == "PS1003" for code, _ in fences)


def test_one_phantom_does_not_fill_another() -> None:
    fences = _lowered_fences(
        "from typing import NewType\n"
        "UserId = NewType('UserId', int)\n"
        "OrderId = NewType('OrderId', int)\n"
        "def takes(x: UserId) -> UserId:\n"
        "    return x\n"
        "print(takes(OrderId(1)))\n"
    )
    assert any(code == "PS1003" for code, _ in fences)


def test_the_constructor_refuses_a_wrong_scalar() -> None:
    fences = _lowered_fences("from typing import NewType\nUserId = NewType('UserId', int)\nprint(UserId('x'))\n")
    assert any(code == "PS1003" and "takes" in message for code, message in fences)


def test_a_name_mismatch_fences_the_declaration() -> None:
    fences = _lowered_fences("from typing import NewType\nUserId = NewType('OrderId', int)\n")
    assert any(code == "PS2002" and "does not match" in message for code, message in fences)


def test_a_class_base_fences_the_declaration() -> None:
    fences = _lowered_fences("from typing import NewType\nclass A:\n    pass\nUserId = NewType('UserId', A)\n")
    assert any(code == "PS2002" for code, _ in fences)


def test_a_newtype_name_is_not_a_value() -> None:
    fences = _lowered_fences("from typing import NewType\nUserId = NewType('UserId', int)\nprint(UserId)\n")
    assert any(code == "PS2002" and "is a NewType" in message for code, message in fences)


def test_an_annotated_local_holds_the_phantom() -> None:
    fences = _lowered_fences(
        "from typing import NewType\n"
        "UserId = NewType('UserId', int)\n"
        "def run() -> int:\n"
        "    x: UserId = UserId(1)\n"
        "    x = 5\n"
        "    return 0\n"
    )
    assert any(code == "PS1003" and "annotation says UserId" in message for code, message in fences)


def test_list_slots_accept_and_enforce_the_phantom() -> None:
    assert (
        _lowered_fences(
            "from typing import NewType\n"
            "UserId = NewType('UserId', int)\n"
            "def run() -> int:\n"
            "    xs: list[UserId] = [UserId(1)]\n"
            "    xs.append(UserId(2))\n"
            "    return len(xs)\n"
        )
        == []
    )
    fences = _lowered_fences(
        "from typing import NewType\n"
        "UserId = NewType('UserId', int)\n"
        "def run() -> int:\n"
        "    xs: list[UserId] = [UserId(1)]\n"
        "    xs.append(2)\n"
        "    return len(xs)\n"
    )
    assert any(code == "PS1003" for code, _ in fences)
    assert (
        _lowered_fences(
            "from typing import NewType\n"
            "UserId = NewType('UserId', int)\n"
            "def run() -> int:\n"
            "    xs: list[int] = [1]\n"
            "    xs.append(UserId(2))\n"
            "    return len(xs)\n"
        )
        == []
    )


def test_optional_slots_carry_the_phantom(tmp_path: Path) -> None:
    source = (
        "from typing import NewType\n"
        "UserId = NewType('UserId', int)\n"
        "def run() -> int:\n"
        "    opt: UserId | None = None\n"
        "    opt = UserId(5)\n"
        "    if opt is not None:\n"
        "        return opt\n"
        "    return 0\n"
        "print(run())\n"
    )
    path = write_case(tmp_path, "optnt.py", source)
    out = str(tmp_path / "optnt.bin")
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", out)
    assert (got.returncode, got.stdout.strip()) == (0, "5")


def test_isinstance_against_a_newtype_stays_a_honest_fence() -> None:
    fences = _lowered_fences(
        "from typing import NewType\nUserId = NewType('UserId', int)\nprint(isinstance(1, UserId))\n"
    )
    assert any(code in {"PS2001", "PS2002"} for code, _ in fences)


def test_a_phantom_fills_a_base_slot_inside_a_generic_call() -> None:
    assert (
        _lowered_fences(
            "from typing import NewType, TypeVar\n"
            "UserId = NewType('UserId', int)\n"
            "T = TypeVar('T')\n"
            "def f(x: int, y: T) -> T:\n"
            "    return y\n"
            "print(f(UserId(1), 'a'))\n"
        )
        == []
    )
    fences = _lowered_fences(
        "from typing import NewType, TypeVar\n"
        "UserId = NewType('UserId', int)\n"
        "T = TypeVar('T')\n"
        "def g(x: UserId, y: T) -> T:\n"
        "    return y\n"
        "print(g(1, 'a'))\n"
    )
    assert any(code == "PS1003" for code, _ in fences)


def test_a_typevar_binds_the_phantom_and_byte_matches(tmp_path: Path) -> None:
    source = (
        "from typing import NewType, TypeVar\n"
        "UserId = NewType('UserId', int)\n"
        "T = TypeVar('T')\n"
        "def h(x: T) -> T:\n"
        "    return x\n"
        "print(h(UserId(1)), h(2))\n"
    )
    path = write_case(tmp_path, "tvnt.py", source)
    out = str(tmp_path / "tvnt.bin")
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", out)
    assert (got.returncode, got.stdout.strip()) == (0, "1 2")


def test_isinstance_against_the_base_narrows_a_phantom_union_arm(tmp_path: Path) -> None:
    source = (
        "from typing import NewType\n"
        "UserId = NewType('UserId', int)\n"
        "def run(x: UserId | str) -> int:\n"
        "    if isinstance(x, int):\n"
        "        return x + 1\n"
        "    return len(x)\n"
        "print(run(UserId(3)), run('hello'))\n"
    )
    path = write_case(tmp_path, "ntunion.py", source)
    out = str(tmp_path / "ntunion.bin")
    got = run_cli("compile", str(path), "--skip-check", "--run", "--emit", "bin", "-o", out)
    assert (got.returncode, got.stdout.strip()) == (0, "4 5")
