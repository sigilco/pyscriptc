# SPDX-License-Identifier: Apache-2.0
"""The native/island marshalling boundary is contract-as-data.

`island-boundary.json` is the seam contract of #2359 for the embedded
CPython boundary. The emitter and runtime used to carry the same kind
codes, cell sizes and pad-lane encoding as independent hard-coded facts;
these tests make drift a local failure instead of a cross-language
miscompile.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from pyscriptc.emit.llvm._abi import AbiMixin

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "src" / "pyscriptc" / "island-boundary.json"
RUNTIME = ROOT / "src" / "pyscriptc" / "runtime" / "ps_island.c"

ROW_KEYS = {
    "code",
    "argField",
    "cellBytes",
    "cellSupported",
    "topLevelInbound",
    "topLevelOutbound",
    "nativeToIsland",
    "islandToNative",
    "notes",
}
DIRECTION_KEYS = {"representation", "inputOwnership", "outputOwnership", "copying"}
RETURN_DIRECTION_KEYS = {"representation", "outputOwnership", "copying"}


def _contract() -> dict:
    data = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert data["$schema"] == "island-boundary/v1"
    return data


def _function_body(text: str, prefix: str) -> str:
    start = text.index(prefix)
    brace = text.index("{", start)
    depth = 0
    for index in range(brace, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[brace + 1 : index]
    raise AssertionError(f"unterminated C function for {prefix}")


def test_boundary_rows_have_the_v1_shape() -> None:
    problems: list[str] = []
    codes: list[int] = []
    for name, row in sorted(_contract()["kinds"].items()):
        if set(row) != ROW_KEYS:
            problems.append(f"{name}: row keys are {sorted(row)}")
            continue
        if not isinstance(row["code"], int) or row["code"] < 0:
            problems.append(f"{name}: bad numeric code")
        codes.append(row["code"])
        if not isinstance(row["argField"], str) or not row["argField"]:
            problems.append(f"{name}: missing the PsArg payload field")
        if row["cellBytes"] is not None and not isinstance(row["cellBytes"], int):
            problems.append(f"{name}: cellBytes is neither null nor an integer")
        for key in ("cellSupported", "topLevelInbound", "topLevelOutbound"):
            if not isinstance(row[key], bool):
                problems.append(f"{name}: {key} is not a boolean")
        if set(row["nativeToIsland"]) != DIRECTION_KEYS:
            problems.append(f"{name}: nativeToIsland keys are {sorted(row['nativeToIsland'])}")
        if set(row["islandToNative"]) != RETURN_DIRECTION_KEYS:
            problems.append(f"{name}: islandToNative keys are {sorted(row['islandToNative'])}")
        for direction in ("nativeToIsland", "islandToNative"):
            for key, value in row[direction].items():
                if not isinstance(value, str) or not value.strip():
                    problems.append(f"{name}.{direction}.{key}: missing contract text")
        if not isinstance(row["notes"], str) or not row["notes"].strip():
            problems.append(f"{name}: missing notes")
    if len(codes) != len(set(codes)):
        problems.append("kind codes are not unique")
    assert not problems, "\n".join(problems)


def test_emitter_kind_codes_match_the_contract() -> None:
    rows = _contract()["kinds"]
    expected = {name: row["code"] for name, row in rows.items() if name != "handle"}
    assert AbiMixin._ISLAND_ARG_CODES == expected
    assert rows["handle"]["code"] == 7


def test_runtime_cell_sizes_match_the_contract() -> None:
    text = RUNTIME.read_text(encoding="utf-8")
    body = _function_body(text, "static int64_t ps_island_elem_size")
    actual: dict[int, int] = {}
    for group in re.finditer(r"((?:\s*case\s+(\d+):\s*)+)\s*return\s+(\d+);", body):
        labels = [int(value) for value in re.findall(r"case\s+(\d+):", group.group(1))]
        for label in labels:
            actual[label] = int(group.group(3))
    rows = _contract()["kinds"]
    expected = {
        row["code"]: row["cellBytes"]
        for name, row in rows.items()
        if name not in {"none", "list", "dict"} and row["cellBytes"] is not None
    }
    assert actual == expected
    assert "if ((pad & 0xff) == 5)" in body, "the nested-list pointer-size fast path moved"
    assert rows["list"]["cellBytes"] == 8


def test_runtime_conversion_arms_match_the_contract() -> None:
    text = RUNTIME.read_text(encoding="utf-8")
    from_arg = _function_body(text, "static PyObject *ps_island_from_arg")
    set_arg = _function_body(text, "static void ps_island_set_arg")
    from_cell = _function_body(text, "static PyObject *ps_island_from_cell")
    set_cell = _function_body(text, "static void ps_island_set_cell")
    problems: list[str] = []
    for name, row in sorted(_contract()["kinds"].items()):
        code = row["code"]
        if row["topLevelInbound"] and f"case {code}:" not in from_arg:
            problems.append(f"{name}: ps_island_from_arg has no case {code}")
        if row["topLevelOutbound"] and f"want == {code}" not in set_arg:
            problems.append(f"{name}: ps_island_set_arg has no want == {code}")
        if row["cellSupported"]:
            if f"pad == {code}" not in from_cell and not (name == "list" and "(pad & 0xff) == 5" in from_cell):
                problems.append(f"{name}: ps_island_from_cell lost its element arm")
            if f"pad == {code}" not in set_cell and not (name == "list" and "(pad & 0xff) == 5" in set_cell):
                problems.append(f"{name}: ps_island_set_cell lost its element arm")
    assert not problems, "\n".join(problems)


def test_pad_examples_match_the_emitter_encoding() -> None:
    pad_rows = _contract()["pad"]
    emitter = AbiMixin()
    examples = {
        "list[int]": {"kind": "list", "elem": {"kind": "int"}},
        "list[list[int]]": {"kind": "list", "elem": {"kind": "list", "elem": {"kind": "int"}}},
        "dict[str, int]": {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "int"}},
    }
    assert set(examples) == set(pad_rows["examples"])
    for spelling, typ in examples.items():
        assert emitter._island_pad(typ) == pad_rows["examples"][spelling], spelling
    assert pad_rows["scalarLaneBits"] == 8
    assert pad_rows["nestedListShift"] == 8
    assert pad_rows["dictKeyShift"] == 16
