"""Validate a JSON document against the pyscriptc envelope schemas.

A deliberate subset of JSON Schema draft 2020-12, exactly the vocabulary
the schema/ documents use: type (including union lists), properties,
required, additionalProperties, enum, const, pattern, items, minimum,
$defs and local/$id-relative $ref. The schemas are the source of truth
for every machine-readable surface (issue #2277); this validator is the
anti-drift gate - small enough to read, dependency-free so the compiler
repo carries no validation dependency for its own schema.

Usage: uv run python scripts/validate_schema.py <schema.json> <document.json>
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


class SchemaError(AssertionError):
    pass


def _type_of(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _resolve(ref: str, root_schema: dict, root_file: Path, cache: dict) -> tuple[dict, dict, Path]:
    """Resolve a local `#/$defs/x` or cross-file `other.schema.json#/$defs/x` ref."""
    if "#" in ref:
        file_part, _, fragment = ref.partition("#")
    else:
        file_part, fragment = ref, ""
    if file_part:
        target_file = (root_file.parent / file_part).resolve()
        if target_file not in cache:
            cache[target_file] = json.loads(target_file.read_text())
        schema = cache[target_file]
    else:
        schema = root_schema
        target_file = root_file
    node = schema
    if fragment.startswith("/"):
        for step in fragment[1:].split("/"):
            node = node[step]
    return node, schema, target_file


def validate(
    value: object, schema: dict, root_schema: dict, root_file: Path, cache: dict, where: str, errors: list[str]
) -> None:
    if "$ref" in schema:
        target, new_root, new_file = _resolve(str(schema["$ref"]), root_schema, root_file, cache)
        validate(value, target, new_root, new_file, cache, where, errors)
        return

    types = schema.get("type")
    if types is not None:
        arms = types if isinstance(types, list) else [types]
        actual = _type_of(value)
        if actual not in arms and not (actual == "integer" and "number" in arms):
            errors.append(f"{where}: type is {actual}, schema wants {'/'.join(arms)}")
            return

    if "const" in schema and value != schema["const"]:
        errors.append(f"{where}: is {value!r}, schema wants exactly {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: {value!r} is not one of {schema['enum']!r}")
    if "pattern" in schema and isinstance(value, str) and not re.match(schema["pattern"], value):
        errors.append(f"{where}: {value!r} does not match {schema['pattern']!r}")
    if "minimum" in schema and isinstance(value, (int, float)) and value < schema["minimum"]:
        errors.append(f"{where}: {value!r} below minimum {schema['minimum']}")

    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{where}: required key {key!r} is absent")
        for key, subschema in props.items():
            if key in value:
                validate(value[key], subschema, root_schema, root_file, cache, f"{where}.{key}", errors)
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(props)
            if extra:
                errors.append(f"{where}: unexpected keys {sorted(extra)}")

    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            validate(item, schema["items"], root_schema, root_file, cache, f"{where}[{index}]", errors)


def validate_document(schema_path: Path, document: object) -> list[str]:
    schema = json.loads(schema_path.read_text())
    cache: dict = {}
    errors: list[str] = []
    validate(document, schema, schema, schema_path.resolve(), cache, "$", errors)
    return errors


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    schema_path = Path(argv[1])
    document = json.loads(Path(argv[2]).read_text())
    errors = validate_document(schema_path, document)
    for error in errors:
        print(f"schema violation: {error}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
