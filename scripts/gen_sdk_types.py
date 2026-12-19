"""Generate the SDK TypedDicts from the envelope schemas (issue #2277).

One schema, two surfaces: the schema/ documents are the source of truth,
the CLI validates against them, and src/pyscriptc/sdk_types.py - the type
surface the SDK (#2278) returns - is generated from them here. The test
suite regenerates and compares, so a schema edit without regeneration
fails CI.

Usage: uv run python scripts/gen_sdk_types.py [--check]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema"
TARGET = ROOT / "src" / "pyscriptc" / "sdk_types.py"

_TYPE_MAP = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "array": "list",
    "object": "dict",
    "null": "None",
}


def _type_name(name: str) -> str:
    return name[0].upper() + name[1:]


def _resolve_def(ref: str) -> tuple[str, str]:
    """The (file, definition name) of a $ref."""
    fragment = ref.partition("#")[2]
    return "", fragment[len("/$defs/") :] if fragment.startswith("/$defs/") else ""


def _def_schema(name: str) -> dict:
    for schema_file in Path(SCHEMA).glob("*.schema.json"):
        schema = json.loads(schema_file.read_text())
        if name in schema.get("$defs", {}):
            return schema["$defs"][name]
    return {}


def _python_type(subschema: dict, root: dict, name_hint: str) -> str:
    if "$ref" in subschema:
        _, defname = _resolve_def(str(subschema["$ref"]))
        if defname:
            target = _def_schema(defname)
            # A scalar definition (the severity enum) projects as its own
            # python type; only object definitions become named TypedDicts.
            if target.get("type") == "object" and "properties" in target:
                return _type_name(defname)
            return _python_type(target, root, defname) if target else "dict"
        return "dict"
    types = subschema.get("type")
    if isinstance(types, list):
        arms = [_python_type({**subschema, "type": arm}, root, name_hint) for arm in types]
        return " | ".join(arms)
    if types == "array":
        items = subschema.get("items", {})
        inner = _python_type(items, root, name_hint) if items else "object"
        return f"list[{inner}]"
    if types == "object":
        additional = subschema.get("additionalProperties")
        if isinstance(additional, dict):
            return f"dict[str, {_python_type(additional, root, name_hint)}]"
        if "properties" in subschema or name_hint in root.get("$defs", {}):
            return name_hint
        return "dict"
    return _TYPE_MAP.get(str(types), "object")


def _emit_def(raw_name: str, subschema: dict, root: dict) -> list[str]:
    name = _type_name(raw_name)
    """One $defs entry as a TypedDict. Only object-shaped definitions with
    declared properties become TypedDicts; scalar aliases emit as assignments."""
    if subschema.get("type") != "object" or "properties" not in subschema:
        return []
    lines = [f"class {name}(TypedDict, total=False):"]
    doc = str(subschema.get("description", "")).split("\n")[0]
    if doc:
        import textwrap

        wrapped = textwrap.fill(doc, 110, initial_indent="    ", subsequent_indent="    ")
        lines.append('    """' + wrapped.lstrip() + '"""')
    for key, prop in sorted(subschema["properties"].items()):
        ptype = _python_type(prop, root, key)
        # TypedDict keys that are not valid identifiers need the functional
        # form; every key the envelope uses today is an identifier.
        lines.append(f"    {key}: {ptype}")
    if len(lines) == 1 or (len(lines) == 2 and doc):
        lines.append("    pass")
    return lines


def generate() -> str:
    out = [
        '"""GENERATED from schema/*.schema.json by scripts/gen_sdk_types.py - do not edit.',
        "",
        "The SDK record types of the machine-readable envelope (issue #2277). The",
        "schema documents are the source of truth; these types are its Python",
        "projection, and the SDK of #2278 returns them. All TypedDicts are",
        "total=False because the envelope evolves by addition: a consumer pins",
        "schemaVersion, never the absence of a key.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "from typing import TypedDict",
        "",
        "",
    ]
    emitted: set[str] = set()
    for schema_file in ("diagnostic.schema.json", "compile-report.schema.json"):
        schema = json.loads((SCHEMA / schema_file).read_text())
        for name, subschema in sorted(schema.get("$defs", {}).items()):
            if name in emitted:
                continue
            lines = _emit_def(name, subschema, schema)
            if lines:
                emitted.add(name)
                out.extend(lines)
                out.append("")
                out.append("")
    # The compile report itself is the root object of its schema, not a $defs entry.
    compile_schema = json.loads((SCHEMA / "compile-report.schema.json").read_text())
    summary = {**compile_schema, "description": compile_schema.get("description", "")}
    lines = _emit_def("CompileReport", summary, compile_schema)
    out.extend(lines)
    out.append("")
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str]) -> int:
    text = generate()
    if "--check" in argv:
        current = TARGET.read_text() if TARGET.exists() else ""
        if current != text:
            print(f"{TARGET} is stale - regenerate with uv run python scripts/gen_sdk_types.py")
            return 1
        print(f"{TARGET} is current")
        return 0
    TARGET.write_text(text)
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
