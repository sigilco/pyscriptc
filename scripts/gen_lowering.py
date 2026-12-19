#!/usr/bin/env python3
"""The lowering-rows generator and validator (issue #2232).

The stdlib surface's table-shaped majority is declared as data rows in
`lowering/<module>.toml`; this script is the only consumer contract of
the schema. Increment 1 is the validation gates (spec section 7): every
row is checked against the wiring, the runtime symbols, the member
clauses, and the support probes it implies, so a row that drifts from
reality fails CI with a named cause. Generation of the wiring itself
lands in the next increments; until then the validator reads the
handwritten wiring as the reality the rows must match.

Usage: `uv run python scripts/gen_lowering.py validate` (exit 1 names
every failure).
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOWERING = ROOT / "lowering"
RUNTIME = ROOT / "src" / "pyscriptc" / "runtime"
RESTLOWER_INIT = ROOT / "src" / "pyscriptc" / "restlower" / "__init__.py"
STDMORE = ROOT / "src" / "pyscriptc" / "stdmore.py"
SUPPORT_DATA = ROOT / "scripts" / "support_data.toml"

SCHEMA_VERSION = 1

_MEMBER_KEYS = {
    "name",
    "kind",
    "class",
    "returns",
    "symbol",
    "params",
    "fence",
    "requires",
    "conflicts",
    "cost",
    "oracle",
}
_PARAM_KEYS = {"name", "type", "const", "default", "required"}
_FENCE_KEYS = {"code", "when", "message"}
_KINDS = {"function", "unsupported"}
_CLASSES = {"pure", "templated", "escape"}
_TYPES = {"int", "str", "bytes", "float", "bool"}


def _fail(errors: list[str], where: str, message: str) -> None:
    errors.append(f"{where}: {message}")


def validate_module(path: Path, errors: list[str]) -> None:
    where = path.name
    rows = tomllib.loads(path.read_text())
    if rows.get("schema") != SCHEMA_VERSION:
        _fail(errors, where, f"schema is {rows.get('schema')!r}, the validator speaks {SCHEMA_VERSION}")
        return
    module = rows.get("module")
    if not isinstance(module, dict) or not module.get("name") or not module.get("runtime"):
        _fail(errors, where, "the [module] table needs name and runtime")
        return
    name = str(module["name"])
    runtime_source = RUNTIME / str(module["runtime"])
    runtime_text = ""
    if runtime_source.exists():
        runtime_text = runtime_source.read_text()
    else:
        _fail(errors, where, f"the runtime compilation unit {module['runtime']} does not exist")
    restlower_text = RESTLOWER_INIT.read_text()
    stdmore_text = STDMORE.read_text()
    support_text = SUPPORT_DATA.read_text() if SUPPORT_DATA.exists() else ""

    members = rows.get("member")
    if not isinstance(members, list) or not members:
        _fail(errors, where, "no [[member]] rows")
        return
    seen: set[str] = set()
    for index, member in enumerate(members):
        at = f"{where} member[{index}]"
        if not isinstance(member, dict):
            _fail(errors, at, "row is not a table")
            continue
        unknown = set(member) - _MEMBER_KEYS
        if unknown:
            _fail(errors, at, f"unknown keys {sorted(unknown)}")
        mname = member.get("name")
        if not mname:
            _fail(errors, at, "row has no name")
            continue
        at = f"{where} {name}.{mname}"
        if mname in seen:
            _fail(errors, at, "duplicate row")
        seen.add(str(mname))
        kind = member.get("kind")
        if kind not in _KINDS:
            _fail(errors, at, f"kind {kind!r} is not one of {sorted(_KINDS)}")
            continue

        if kind == "unsupported":
            fence = member.get("fence")
            if not isinstance(fence, dict) or not fence.get("code") or not fence.get("message"):
                _fail(errors, at, "an unsupported row declares its fence code and message")
            continue

        # A function row.
        mclass = member.get("class")
        if mclass not in _CLASSES:
            _fail(errors, at, f"class {mclass!r} is not one of {sorted(_CLASSES)}")
        symbol = member.get("symbol")
        if not symbol:
            _fail(errors, at, "no runtime symbol")
        elif runtime_text and not re.search(rf"\b{re.escape(str(symbol))}\b", runtime_text):
            _fail(errors, at, f"symbol {symbol} is not in {module['runtime']} (the never-emitted-symbol gate)")
        if not member.get("returns"):
            _fail(errors, at, "no return kind")

        params = member.get("params", [])
        if not isinstance(params, list):
            _fail(errors, at, "params is not a list")
            params = []
        for pindex, param in enumerate(params):
            pat = f"{at} param[{pindex}]"
            if not isinstance(param, dict):
                _fail(errors, pat, "param is not a table")
                continue
            unknown = set(param) - _PARAM_KEYS
            if unknown:
                _fail(errors, pat, f"unknown keys {sorted(unknown)}")
            if not param.get("name"):
                _fail(errors, pat, "no name")
            ptype = param.get("type")
            arms = ptype if isinstance(ptype, list) else [ptype]
            if not arms or any(arm not in _TYPES for arm in arms):
                _fail(errors, pat, f"type {ptype!r} is not one of {sorted(_TYPES)} (or a list of them)")
            if param.get("required") and param.get("default") is not None:
                _fail(errors, pat, "required and default exclude each other")

        # The wiring gates: the row must be reachable end to end. These
        # read the handwritten wiring as text; when generation lands the
        # same assertions hold of the generated sections.
        if f'("{name}", "{mname}")' not in restlower_text:
            _fail(errors, at, "no dispatch row in restlower/__init__.py (the forgotten-wiring gate)")
        if f'"{mname}"' not in stdmore_text or f'"{name}"' not in stdmore_text:
            _fail(errors, at, "no member_callable clause in stdmore.py")
        probe_hit = re.search(rf"{re.escape(str(mname))}\(", support_text)
        if not probe_hit:
            _fail(errors, at, "no compile-positive probe in support_data.toml")


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "validate"
    if command != "validate":
        print(f"gen_lowering: unknown command {command!r} (only `validate` exists in increment 1)", file=sys.stderr)
        return 2
    rows_dir = Path(argv[2]) if len(argv) > 2 else LOWERING
    errors: list[str] = []
    rows_files = sorted(rows_dir.glob("*.toml"))
    if not rows_files:
        errors.append("lowering/: no row files")
    for path in rows_files:
        if path.name == "features.toml":
            continue
        validate_module(path, errors)
    if errors:
        for error in errors:
            print(f"lowering-rows: {error}", file=sys.stderr)
        return 1
    print(f"lowering-rows: {len(rows_files)} row files validate clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
