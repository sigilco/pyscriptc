# SPDX-License-Identifier: Apache-2.0
"""Annotated metadata survives on the IR class field entries (epic #1659 slice 1).

The type system erases Annotated metadata exactly like CPython does at runtime,
but validation constraints ride annotations, so the statically analyzable forms
survive on the field entries for the validation generator to consume. The
committed differential probe `probes/differential/annotated_field.py` pins the
behavioral parity.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT
from tests.test_runtime_divergences import compile_and_run

ZIG = shutil.which("zig") is not None
PROBE = ROOT / "probes" / "differential" / "annotated_field.py"
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}


def _oracle() -> str:
    pinned = Path.home() / ".local/share/uv/python"
    candidates = sorted(pinned.glob("cpython-3.14.*-*/bin/python3"))
    if candidates:
        return str(candidates[-1])
    return sys.executable


def _compile_ir(tmp_path: Path, source: str) -> dict:
    path = tmp_path / "case.py"
    path.write_text(source, encoding="utf-8")
    debug = tmp_path / "dbg"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--emit",
            "bin",
            "-o",
            str(tmp_path / "case.bin"),
            "--debug-dir",
            str(debug),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise AssertionError(f"compile failed:\n{proc.stderr.decode('utf-8', 'replace')}")
    return json.loads((debug / "ir.json").read_text())


def _fields(ir: dict, class_name: str) -> dict[str, dict]:
    for cls in ir.get("classes", []):
        if cls["name"] == class_name:
            return {field["name"]: field for field in cls["fields"]}
    raise AssertionError(f"class {class_name} not in IR")


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_field_call_kwargs_survive(tmp_path: Path) -> None:
    ir = _compile_ir(
        tmp_path,
        "from dataclasses import dataclass\n"
        "from typing import Annotated\n"
        "@dataclass\n"
        "class User:\n"
        "    name: str\n"
        "    age: Annotated[int, Field(ge=0, le=150)]\n"
        "u = User(name='x', age=1)\n"
        "print(u.age)\n",
    )
    fields = _fields(ir, "User")
    assert "annotated" not in fields["name"]
    assert fields["age"]["annotated"] == [{"form": "call", "name": "Field", "args": [], "kwargs": {"ge": 0, "le": 150}}]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_constant_and_ref_forms(tmp_path: Path) -> None:
    ir = _compile_ir(
        tmp_path,
        "from dataclasses import dataclass\n"
        "from typing import Annotated\n"
        "@dataclass\n"
        "class M:\n"
        "    a: Annotated[int, 'note', 42]\n"
        "    b: Annotated[str, some.marker]\n"
        "m = M(a=1, b='x')\n"
        "print(m.a)\n",
    )
    fields = _fields(ir, "M")
    assert fields["a"]["annotated"] == [
        {"form": "const", "value": "note"},
        {"form": "const", "value": 42},
    ]
    assert fields["b"]["annotated"] == [{"form": "ref", "name": "some.marker"}]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_negative_constants_fold(tmp_path: Path) -> None:
    ir = _compile_ir(
        tmp_path,
        "from dataclasses import dataclass\n"
        "from typing import Annotated\n"
        "@dataclass\n"
        "class M:\n"
        "    a: Annotated[int, Field(ge=-5, le=-1)]\n"
        "m = M(a=-3)\n"
        "print(m.a)\n",
    )
    fields = _fields(ir, "M")
    assert fields["a"]["annotated"][0]["kwargs"] == {"ge": -5, "le": -1}


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_opaque_marker_never_drops_silently(tmp_path: Path) -> None:
    ir = _compile_ir(
        tmp_path,
        "from dataclasses import dataclass\n"
        "from typing import Annotated\n"
        "@dataclass\n"
        "class M:\n"
        "    a: Annotated[int, Field(ge=len(input()))]\n"
        "m = M(a=1)\n"
        "print(m.a)\n",
    )
    fields = _fields(ir, "M")
    assert fields["a"]["annotated"] == [{"form": "opaque"}]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_positional_constant_args(tmp_path: Path) -> None:
    ir = _compile_ir(
        tmp_path,
        "from dataclasses import dataclass\n"
        "from typing import Annotated\n"
        "@dataclass\n"
        "class M:\n"
        "    a: Annotated[int, Range(0, 10)]\n"
        "m = M(a=1)\n"
        "print(m.a)\n",
    )
    fields = _fields(ir, "M")
    assert fields["a"]["annotated"] == [{"form": "call", "name": "Range", "args": [0, 10], "kwargs": {}}]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    source = PROBE.read_text(encoding="utf-8")
    path = tmp_path / "probe.py"
    path.write_text(source, encoding="utf-8")
    got = compile_and_run(tmp_path, "probe.py", source)
    want = subprocess.run(
        [_oracle(), str(path)],
        capture_output=True,
        timeout=120,
        cwd=tmp_path,
    )
    assert got == (want.stdout, want.stderr, want.returncode)
