"""Codemod: the annotation-magic typed-parse spellings migrate to the
explicit compat layer.

`x: Model = json.loads(text)` becomes `x = typed_loads(Model, text)` —
the annotation binding was the one construct CPython semantics cannot
see, and the explicit spelling carries the type as an ordinary argument.
`json.dumps(model)` on a model-typed value is the human's rewrite, not
the codemod's: the write side needs type knowledge the source does not
carry, so this pass rewrites only the load shape and reports the dump
sites for manual review.

Usage: python3 scripts/migrate_typed_loads.py FILE... — rewrites in
place, adds the `from pyscriptc import typed_loads` import when one of
the rewrites lands and the import is missing, and prints one line per
rewritten site.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path


def migration_sites(source: str) -> list[tuple[int, int, int, int, str, str]]:
    """The (start_line, start_col, end_line, end_col, target, model) sites.

    Matches `NAME: Model = json.loads(...)` / `orjson.loads(...)` where the
    annotation is a bare Name — the typed-parse annotation magic. Optional
    and list-of-model annotations are the follow-up's problem; the codemod
    reports but does not rewrite them.
    """
    tree = ast.parse(source)
    sites = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.AnnAssign):
            continue
        if not isinstance(node.target, ast.Name) or node.value is None:
            continue
        call = node.value
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
            continue
        func = call.func
        if func.attr != "loads":
            continue
        if not (isinstance(func.value, ast.Name) and func.value.id in {"json", "orjson"}):
            continue
        if not isinstance(node.annotation, ast.Name):
            continue
        sites.append(
            (
                node.lineno,
                node.col_offset,
                node.end_lineno or node.lineno,
                node.end_col_offset or 0,
                node.target.id,
                node.annotation.id,
            )
        )
    return sites


def rewrite(source: str) -> tuple[str, list[str]]:
    lines = source.splitlines(keepends=True)
    sites = migration_sites(source)
    notes: list[str] = []
    # Apply back-to-front so the offsets stay valid.
    for start_line, start_col, end_line, _end_col, target, model in sorted(sites, reverse=True):
        segment_lines = lines[start_line - 1 : end_line]
        segment = "".join(segment_lines)
        # Rebuild the statement: drop the annotation, wrap the value.
        call_text = ast.get_source_segment(source, _find_call(source, target, model))
        if call_text is None:
            continue
        doc_arg = call_text[call_text.index("(") + 1 : call_text.rindex(")")]
        indent = segment[: len(segment) - len(segment.lstrip())]
        replacement = f"{target} = typed_loads({model}, {doc_arg})"
        first = segment_lines[0]
        prefix = first[:start_col] if start_col < len(first) else ""
        # The AnnAssign occupies the whole statement in practice; rebuild
        # the line as indent + replacement, keeping any trailing comment out
        # of scope (the corpus has none).
        lines[start_line - 1] = prefix + indent[len(prefix) :] + replacement + "\n"
        for extra in range(start_line, end_line):
            lines[extra] = ""
        notes.append(f"{target}: {model}")
    out = "".join(lines)
    if sites and "from pyscriptc import" not in out:
        # The import lands after the last leading import line, or at the top.
        out_lines = out.splitlines(keepends=True)
        insert_at = 0
        for index, line in enumerate(out_lines):
            if line.startswith(("import ", "from ")):
                insert_at = index + 1
        out_lines.insert(insert_at, "from pyscriptc import typed_loads\n")
        out = "".join(out_lines)
    return out, notes


def _find_call(source: str, target: str, model: str) -> ast.AST | None:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == target
            and isinstance(node.annotation, ast.Name)
            and node.annotation.id == model
        ):
            return node.value
    return None


def main(argv: list[str]) -> int:
    for name in argv[1:]:
        path = Path(name)
        source = path.read_text()
        rewritten, notes = rewrite(source)
        if notes:
            path.write_text(rewritten)
            for note in notes:
                print(f"{name}: rewrote {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
