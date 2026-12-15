# SPDX-License-Identifier: Apache-2.0
"""The model_dump filter keywords of typed_dumps: `exclude` and `include`
as constant field-name sets, `exclude_none` as a bool literal (the pydantic
gap slice of the reference-client spike).

The compiled writer is the filter: excluded fields never enter the static
table the dump walks, so the runtime needs no mask machinery at all.
`exclude_none` is data-dependent, so it rides a new writer flag bit and
drops null optional fields at every depth. The twin answers the same
document interpreted, so one probe text is the oracle both worlds."""

from __future__ import annotations

import sys
from pathlib import Path

from tests.test_gates import ROOT
from tests.test_json_typed_model import compile_error
from tests.test_runtime_divergences import compile_and_run

sys.path.insert(0, str(ROOT / "src"))

MODEL = """
import json
from pyscriptc import typed_loads, typed_dumps
from dataclasses import dataclass, field

@dataclass
class Pet:
    kind: str
    age: int

@dataclass
class User:
    pet: Pet
    name: str
    age: int
    password: str = ""
    nickname: str | None = None

%s
"""


def oracle(tmp_path: Path, name: str, source: str) -> bytes:
    """The CPython twin's answer to the same probe text: the oracle every
    compiled assertion diffs against, so the two worlds cannot drift apart
    without the test noticing. Runs as a real module subprocess because
    get_type_hints resolves forward references off sys.modules."""
    import subprocess
    import sys as sys_

    path = tmp_path / (name + "_oracle.py")
    path.write_text(source)
    import os

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run([sys_.executable, str(path)], capture_output=True, env=env, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(f"oracle failed:\n{proc.stderr.decode('utf-8', 'replace')}")
    return proc.stdout


CASES = {
    "exclude_one": 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3, password="pw")\nprint(typed_dumps(u, exclude={"password"}))',
    "exclude_many": 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3, password="pw")\nprint(typed_dumps(u, exclude={"password", "nickname"}))',
    "include": 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3, password="pw")\nprint(typed_dumps(u, include={"name", "age"}))',
    "exclude_none": 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3)\nprint(typed_dumps(u, exclude_none=True))',
    "exclude_none_nested": 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3)\nprint(typed_dumps(u, exclude_none=True))\nu2 = User(pet=Pet(kind="dog", age=1), name="y", age=4, nickname="n")\nprint(typed_dumps(u2, exclude_none=True))',
    "exclude_frozenset": 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3, password="pw")\nprint(typed_dumps(u, exclude=frozenset({"password"})))',
    "list_root": 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3, password="pw")\nprint(typed_dumps([u, u], exclude={"password"}))',
    "roundtrip": 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3, password="pw")\nprint(typed_dumps(u, exclude={"password", "nickname"}))\nback = typed_loads(User, typed_dumps(u, exclude={"password", "nickname"}))\nprint(typed_dumps(back))',
}


def test_dumps_filtering_matches_the_twin(tmp_path: Path) -> None:
    for name, body in CASES.items():
        source = MODEL % body
        stdout, stderr, rc = compile_and_run(tmp_path, "json_filter_" + name, source)
        assert rc == 0, stderr
        assert stdout == oracle(tmp_path, name, source), name


def test_dumps_filter_unknown_field_fences(tmp_path: Path) -> None:
    source = MODEL % 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3)\nprint(typed_dumps(u, exclude={"nope"}))'
    err = compile_error(tmp_path, "json_filter_unknown", source)
    assert "not a field of" in err


def test_dumps_filter_dynamic_set_fences(tmp_path: Path) -> None:
    source = MODEL % 'u = User(pet=Pet(kind="cat", age=2), name="x", age=3)\nnames = {"password"}\nprint(typed_dumps(u, exclude=names))'
    err = compile_error(tmp_path, "json_filter_dyn", source)
    assert "constant set of field names" in err
