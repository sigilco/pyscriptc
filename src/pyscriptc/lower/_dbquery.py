"""The db veneer's compile-time desugar (issue #1872).

`db_query(Model, conn, sql, params)` and its siblings are compile-time
intrinsics of the `pyscriptc` package: under CPython they run as ordinary
Python in `_runtime_db`; the compiler rewrites each call into a per-model
helper the ordinary lowering already carries — the fetchone loop, the
description narrow, the name-keyed dict assembly and the typed parse per
row, proven byte-exact against the vendored sqlite adapter. The helper is
synthesized once per model and the call site reads as the plain helper
call, so no new IR machinery exists for the veneer at all.

The v1 constraints the rewrite refuses honestly:

- the model is a bare class name (the typed-parse rule);
- the connection comes through the `import sqlite3` spelling, since the
  synthesized helper annotates `sqlite3.Connection` — the byte-exact
  lane's canonical import;
- the arguments are positional, matching the pure-Python signature.
"""

from __future__ import annotations

import ast

from pyscriptc.tacc import tset

DB_MEMBERS = {"db_query", "db_query_one", "db_execute"}

_HELPER_PREFIX = "__ps_db_"


def _helper_source(kind: str, model: str) -> str:
    """The synthesized helper's source, parsed into the module tree.

    Every shape inside is the probe-proven composition: the description
    narrow, the fetchone loop, the positional-to-named assembly, the JSON
    document the typed parse validates. Annotations are exactly the ones
    inference cannot supply; everything else infers.
    """
    if kind == "db_query":
        return (
            f"def {_HELPER_PREFIX}query_{model}(conn: sqlite3.Connection, sql: str, "
            f"params: list[object]) -> list[{model}]:\n"
            "    cur = conn.execute(sql, params)\n"
            "    desc: list[str] = []\n"
            "    raw_desc = cur.description\n"
            "    if raw_desc is not None:\n"
            "        desc = raw_desc\n"
            f"    out: list[{model}] = []\n"
            "    while True:\n"
            "        row = cur.fetchone()\n"
            "        if row is None:\n"
            "            break\n"
            "        doc: dict[str, object] = {}\n"
            "        i: int = 0\n"
            "        for name in desc:\n"
            "            doc[name] = row[i]\n"
            "            i += 1\n"
            "        text: str = json.dumps(doc)\n"
            f"        item: {model} = parse({model}, text)\n"
            "        out.append(item)\n"
            "    return out\n"
        )
    if kind == "db_query_one":
        return (
            f"def {_HELPER_PREFIX}query_one_{model}(conn: sqlite3.Connection, sql: str, "
            f"params: list[object]) -> {model} | None:\n"
            f"    rows: list[{model}] = {_HELPER_PREFIX}query_{model}(conn, sql, params)\n"
            "    if len(rows) > 1:\n"
            '        raise ValueError("db_query_one: the query answers more than one row")\n'
            "    if len(rows) == 0:\n"
            "        return None\n"
            "    return rows[0]\n"
        )
    return (
        f"def {_HELPER_PREFIX}execute(conn: sqlite3.Connection, sql: str, params: list[object]) -> int:\n"
        "    cur = conn.execute(sql, params)\n"
        "    conn.commit()\n"
        "    return cur.rowcount\n"
    )


def _island_helper_source(kind: str, model: str) -> str:
    """The helper body the embedded CPython island executes.

    The native helper is written against pyscriptc's compile-native sqlite
    surface, whose `description` intentionally carries only column names.
    Inside embedded CPython, sqlite is the real stdlib module, so the seed
    delegates to the pure-Python veneer instead; that veneer implements the
    stdlib cursor contract exactly (issue #2754).
    """
    facade = f"__ps_facade_{kind}"
    if kind == "db_query":
        name = f"{_HELPER_PREFIX}query_{model}"
    elif kind == "db_query_one":
        name = f"{_HELPER_PREFIX}query_one_{model}"
    else:
        name = f"{_HELPER_PREFIX}execute"
    args = "(conn, sql, params)"
    if kind in {"db_query", "db_query_one"}:
        call = f"{facade}({model}, conn, sql, params)"
    else:
        call = f"{facade}(conn, sql, params)"
    return f"def {name}{args}:\n    return {call}\n"


def _synthesize(kind: str, model: str | None) -> ast.FunctionDef:
    assert model is not None or kind == "db_execute"
    source = _helper_source(kind, model or "")
    module = ast.parse(source)
    fn = module.body[0]
    assert isinstance(fn, ast.FunctionDef)
    # The helper has no source span in the user file. Island seed extraction
    # must unparse it instead of reading its line numbers back against that
    # file (issue #2754).
    fn._pyscriptc_synthesized = True
    fn._pyscriptc_island_source = _island_helper_source(kind, model or "")
    fn._pyscriptc_seed_imports = (f"from pyscriptc import {kind} as __ps_facade_{kind}",)
    return fn


def rewrite_db_queries(tree: ast.Module, names: dict[str, str]) -> tuple[ast.Module, bool]:
    """Rewrite the db veneer spellings into synthesized helper calls.

    `names` is the compat-import scan's local-name to intrinsic table; the
    rewrite extends it so the synthesized helpers' `parse` spelling
    binds as the intrinsic even when the user never imported it. Returns
    the tree plus whether the json import was added, so the caller can
    report the desugar in effect.
    """
    local_to_intrinsic = {local: intrinsic for local, intrinsic in names.items() if intrinsic in DB_MEMBERS}
    if not local_to_intrinsic:
        return tree, False

    helpers: dict[str, ast.FunctionDef] = {}
    used_query_models: set[str] = set()

    def _rewrite_call(node: ast.AST) -> None:
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            if not isinstance(child.func, ast.Name):
                continue
            intrinsic = local_to_intrinsic.get(child.func.id)
            if intrinsic is None:
                continue
            model: str | None = None
            if intrinsic in {"db_query", "db_query_one"}:
                if not child.args or not isinstance(child.args[0], ast.Name):
                    continue
                model = child.args[0].id
                key = f"{intrinsic}:{model}"
                if key not in helpers:
                    tset(helpers, key, _synthesize(intrinsic, model))
                if intrinsic == "db_query_one":
                    used_query_models.add(model)
                rest = child.args[1:]
            else:
                key = "db_execute"
                if key not in helpers:
                    tset(helpers, key, _synthesize(intrinsic, None))
                rest = child.args
            helper_name = str(helpers[key].name)
            while len(rest) < 3:
                rest.append(ast.List(elts=[], ctx=ast.Load()))
            child.func = ast.Name(id=helper_name, ctx=ast.Load())
            child.args = rest[:3]

    for stmt in tree.body:
        _rewrite_call(stmt)

    if not helpers:
        return tree, False

    for model in sorted(used_query_models):
        key = f"db_query:{model}"
        if key not in helpers:
            tset(helpers, key, _synthesize("db_query", model))

    # The json import the helpers need: present already or prepended. A
    # duplicate binds the same module object, so the check is cosmetic —
    # but the rewrite keeps the tree clean anyway.
    has_json = any(
        isinstance(stmt, ast.Import) and any(alias.name == "json" for alias in stmt.names) for stmt in tree.body
    )
    added_json = False
    if not has_json:
        json_import = ast.Import(names=[ast.alias(name="json")])
        if tree.body:
            json_import = ast.fix_missing_locations(ast.copy_location(json_import, tree.body[0]))
        insert_at = 0
        if (
            tree.body
            and isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)
            and isinstance(tree.body[0].value.value, str)
        ):
            insert_at = 1
        while insert_at < len(tree.body):
            stmt = tree.body[insert_at]
            if not (isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__" and not stmt.level):
                break
            insert_at += 1
        json_import._pyscriptc_synthesized = True
        tree.body.insert(insert_at, json_import)
        added_json = True

    # parse binds as the intrinsic inside the synthesized helpers
    # whether or not the user imported it.
    names.setdefault("parse", "parse")

    for key in sorted(helpers):
        tree.body.append(helpers[key])
    return tree, added_json
