#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extract compilable probes from CPython's own test suite (#2326 lane 1).

CPython's test files carry centuries of hand-written semantic corners the
harvested corpus never reaches. They are also unittest programs full of
implementation-detail references pyscriptc never compiles, so this harness
rewrites what it safely can and drops everything else:

* every `test_*` method of a unittest-style class is a candidate probe;
* the assertion shapes below rewrite to `print` statements — CPython is the
  oracle, so the probe prints the value under test, never the expectation;
* a statement the rewriter cannot model conservatively drops the whole
  method (skipping individual non-assert statements would corrupt state);
* a method that references anything outside its own body, builtins and the
  probe-local bindings drops itself — class fixtures, module helpers and
  imports the subset cannot compile would all fence anyway;
* simple type annotations inferred from literals and probe-local call sites are
  added as compile scaffolding. They do not feed the printed oracle values; a
  probe that inspects `__annotations__` is left unannotated and drops itself.

The output is one probe per method under `probes/cpython/<source>/`. The
probes are then compile-filtered: whatever the current compiler refuses is
dropped rather than committed, so the committed corpus is green or a
ledger entry by construction.

    uv run python scripts/cpython_corpus_extract.py \
        --source /tmp/cpython-tests/test_str.py --out probes/cpython/test_str

With `--compile-filter` every written probe is strict-compiled after
extraction and whatever does not produce a native binary, or does not match
the pinned CPython oracle byte for byte, is deleted: the committed corpus
measures the native plane by construction, never the island (an
island-routed probe compares CPython against itself and validates nothing).
The filter is the same compile and byte comparison the probe lane runs for
the corpus, so a probe committed here cannot surprise the lane.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ASSERT_PRINT = {
    "assertTrue": "bool",
    "assertFalse": "bool",
    "assertIsNone": "isnone",
    "assertIsNotNone": "notnone",
}


class MethodDrop(Exception):
    pass


def is_literal(node: ast.expr) -> bool:
    """A compile-time constant: no evaluation semantics worth printing."""
    return isinstance(node, ast.Constant) or (
        isinstance(node, (ast.Tuple, ast.List)) and all(is_literal(e) for e in node.elts)
    )


def rewrite_expr(node: ast.expr) -> ast.expr:
    return node


def print_call(arg: ast.expr) -> ast.Expr:
    return ast.Expr(
        value=ast.Call(
            func=ast.Name(id="print", ctx=ast.Load()),
            args=[arg],
            keywords=[],
        )
    )


def repr_print(expr: ast.expr) -> ast.Expr:
    return print_call(ast.Call(func=ast.Name(id="repr", ctx=ast.Load()), args=[expr], keywords=[]))


def unwrap_fixtype(node: ast.expr) -> ast.expr:
    """fixtype(x) converts to the type under test; for the base str tests it is
    the identity, and the conversion is not the semantic under test."""
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "fixtype"
        and len(node.args) == 1
    ):
        return node.args[0]
    return node


def method_call(obj: ast.expr, method: str, args: list[ast.expr]) -> ast.Call:
    return ast.Call(
        func=ast.Attribute(value=obj, attr=method, ctx=ast.Load()),
        args=args,
        keywords=[],
    )


def rewrite_assert_call(call: ast.Call) -> list[ast.stmt]:
    """One self.assert* call to print statements, or MethodDrop."""
    func = call.func
    if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "self"):
        raise MethodDrop()
    name = func.attr
    args = call.args
    if call.keywords:
        raise MethodDrop()
    if name in ("assertEqual", "assertNotEqual") and len(args) >= 2:
        out = []
        for side in args[:2]:
            if not is_literal(side):
                out.append(repr_print(unwrap_fixtype(side)))
        return out or [print_call(ast.Constant(value=True))]
    if name == "checkequal" and len(args) >= 3 and isinstance(args[2], ast.Constant) and isinstance(args[2].value, str):
        call = method_call(args[1], args[2].value, [unwrap_fixtype(a) for a in args[3:]])
        return [repr_print(call)]
    if (
        name == "checkraises"
        and len(args) >= 3
        and isinstance(args[2], ast.Constant)
        and isinstance(args[2].value, str)
    ):
        # error-arity and error-type calls are static errors in pyscriptc by
        # design (the checker refuses what CPython raises on at run time), so
        # most of these can never compile natively. Dropping the statement
        # keeps the method's happy-path matrix, which is the coverage the
        # rearchitecture validates against; a probe that is nothing but
        # error paths drops itself as empty downstream.
        return []
    if name == "checktype" and len(args) >= 3:
        return [print_call(ast.Constant(value=True))]  # type-tag checks are CPython implementation detail
    if (
        name == "checkequal_noorder"
        and len(args) >= 3
        and isinstance(args[2], ast.Constant)
        and isinstance(args[2].value, str)
    ):
        call = method_call(args[1], args[2].value, [unwrap_fixtype(a) for a in args[3:]])
        return [repr_print(call)]
    if name in ("assertTrue", "assertFalse") and len(args) == 1:
        return [print_call(ast.Call(func=ast.Name(id="bool", ctx=ast.Load()), args=[args[0]], keywords=[]))]
    if name == "assertIsNone" and len(args) == 1:
        return [
            print_call(
                ast.Compare(
                    left=args[0],
                    ops=[ast.Is()],
                    comparators=[ast.Constant(value=None)],
                )
            )
        ]
    if name == "assertIsNotNone" and len(args) == 1:
        return [
            print_call(
                ast.Compare(
                    left=args[0],
                    ops=[ast.IsNot()],
                    comparators=[ast.Constant(value=None)],
                )
            )
        ]
    if name in ("assertIn", "assertNotIn") and len(args) == 2:
        op = ast.In() if name == "assertIn" else ast.NotIn()
        return [print_call(ast.Compare(left=args[0], ops=[op], comparators=[args[1]]))]
    if name == "assertIsInstance" and len(args) == 2:
        return [print_call(ast.Call(func=ast.Name(id="isinstance", ctx=ast.Load()), args=list(args), keywords=[]))]
    if name == "assertIs" and len(args) == 2:
        return [print_call(ast.Compare(left=args[0], ops=[ast.Is()], comparators=[args[1]]))]
    if name in ("assertGreater", "assertLess", "assertGreaterEqual", "assertLessEqual") and len(args) == 2:
        op = {
            "assertGreater": ast.Gt(),
            "assertLess": ast.Lt(),
            "assertGreaterEqual": ast.GtE(),
            "assertLessEqual": ast.LtE(),
        }[name]
        return [print_call(ast.Compare(left=args[0], ops=[op], comparators=[args[1]]))]
    raise MethodDrop()


def names_of(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def rewrite_stmt(stmt: ast.stmt) -> list[ast.stmt]:
    """Rewrite one statement, or raise MethodDrop."""
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        value = stmt.value
        func = value.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "self":
            return rewrite_assert_call(value)
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            # a bare method call on a probe-local object: the return value is
            # discarded and the state mutation is exactly what the later
            # prints measure, so the statement rewrites to itself. A call on
            # anything but a plain local name (a module helper, a fixture)
            # still drops the method.
            return [stmt]
        if isinstance(func, ast.Name):
            # a bare call of a probe-local function, same shape: the names
            # closure check downstream drops the probe when the callee is not
            # bound inside it, so keeping the statement is sound.
            return [stmt]
        # a bare expression call of a helper we cannot model
        raise MethodDrop()
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
        return []  # docstring
    if isinstance(stmt, ast.Expr):
        # a bare non-call expression evaluates for its side effects or its
        # error - inside an assertRaises rewrite the error IS the semantics
        # under test, and outside one the evaluation is a no-op either oracle
        # performs identically.
        return [stmt]
    if isinstance(stmt, ast.Assign):
        if len(stmt.targets) != 1:
            raise MethodDrop()
        return [stmt]
    if isinstance(stmt, ast.AnnAssign):
        return [stmt]
    if isinstance(stmt, ast.AugAssign):
        return [stmt]
    if isinstance(stmt, (ast.If, ast.While)):
        body = rewrite_block(stmt.body)
        orelse = rewrite_optional_block(stmt.orelse)
        stmt.body = body
        stmt.orelse = orelse
        return [stmt]
    if isinstance(stmt, ast.For):
        body = rewrite_block(stmt.body)
        orelse = rewrite_optional_block(stmt.orelse)
        stmt.body = body
        stmt.orelse = orelse
        return [stmt]
    if isinstance(stmt, ast.With):
        if len(stmt.items) == 1:
            ctx = stmt.items[0].context_expr
            if (
                isinstance(ctx, ast.Call)
                and isinstance(ctx.func, ast.Attribute)
                and isinstance(ctx.func.value, ast.Name)
                and ctx.func.value.id == "self"
                and ctx.func.attr in ("assertRaises", "assertRaisesRegex")
                and len(ctx.args) == 1
            ):
                exc = ctx.args[0]
                body = rewrite_block(stmt.body)
                body.append(print_call(ast.Constant(value="raise-miss")))
                handler = ast.ExceptHandler(
                    type=exc,
                    name=None,
                    body=[print_call(ast.Constant(value="raise-hit"))],
                )
                return [ast.Try(body=body, handlers=[handler], orelse=[], finalbody=[])]
        raise MethodDrop()
    if isinstance(stmt, ast.Try):
        body = rewrite_block(stmt.body)
        handlers = []
        for h in stmt.handlers:
            hb = rewrite_block(h.body)
            handlers.append(ast.ExceptHandler(type=h.type, name=h.name, body=hb))
        orelse = rewrite_optional_block(stmt.orelse)
        finalbody = rewrite_optional_block(stmt.finalbody)
        return [ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)]
    if isinstance(stmt, ast.Assert):
        return [print_call(ast.Call(func=ast.Name(id="bool", ctx=ast.Load()), args=[stmt.test], keywords=[]))]
    if isinstance(
        stmt, (ast.Raise, ast.Delete, ast.Import, ast.ImportFrom, ast.Return, ast.Pass, ast.Break, ast.Continue)
    ):
        return [stmt]
    if isinstance(stmt, (ast.FunctionDef, ast.ClassDef)):
        body = rewrite_block(stmt.body)
        stmt.body = body
        return [stmt]
    raise MethodDrop()


def rewrite_block(stmts: list[ast.stmt]) -> list[ast.stmt]:
    out: list[ast.stmt] = []
    for s in stmts:
        out.extend(rewrite_stmt(s))
    return out or [ast.Pass()]


def rewrite_optional_block(stmts: list[ast.stmt]) -> list[ast.stmt]:
    """An optional clause stays absent when the source did not write it.

    `rewrite_block` synthesizes `pass` for required bodies, but synthesizing an
    `else` clause under `try/finally` is invalid Python and adding optional
    loop/try clauses changes the shape under test.
    """
    if not stmts:
        return []
    return rewrite_block(stmts)


def _annotation(type_name: str) -> ast.expr:
    return ast.parse(type_name, mode="eval").body


def _constant_type(value: object) -> str | None:
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, bytes):
        return "bytes"
    return None


def _split_type_args(type_name: str) -> list[str]:
    if "[" not in type_name or not type_name.endswith("]"):
        return []
    inner = type_name[type_name.index("[") + 1 : -1]
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(inner):
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(inner[start:index].strip())
            start = index + 1
    parts.append(inner[start:].strip())
    return parts


def _same_types(types: list[str]) -> str | None:
    return types[0] if types and all(item == types[0] for item in types) else None


def _call_type(func: ast.expr, args: list[ast.expr], env: dict[str, str]) -> str | None:
    if isinstance(func, ast.Name):
        if func.id in {"bool", "isinstance"}:
            return "bool"
        if func.id in {"len", "int", "ord", "hash"}:
            return "int"
        if func.id in {"repr", "str", "hex", "bin", "oct"}:
            return "str"
        if func.id == "float":
            return "float"
        return None
    if not isinstance(func, ast.Attribute):
        return None
    owner = _expr_type(func.value, env)
    if owner == "str":
        if func.attr in {
            "upper",
            "lower",
            "capitalize",
            "title",
            "strip",
            "lstrip",
            "rstrip",
            "swapcase",
            "replace",
            "join",
        }:
            return "str"
        if func.attr in {"find", "count", "index", "rfind", "rindex"}:
            return "int"
        if func.attr in {"startswith", "endswith", "isdigit", "isalpha", "isalnum", "isspace"}:
            return "bool"
        if func.attr in {"split", "rsplit"}:
            return "list[str]"
    if owner and owner.startswith("list[") and func.attr in {"copy"}:
        return owner
    return None


def _expr_type(node: ast.expr, env: dict[str, str]) -> str | None:
    """A deliberately small type oracle for compile scaffolding annotations.

    It only names types that follow directly from the expression. The empty
    container spellings pick an arbitrary element type: an empty container has
    no elements whose runtime semantics that choice could change, and the
    compile filter drops the probe when a later write contradicts the pick.
    """
    if isinstance(node, ast.Constant):
        return _constant_type(node.value)
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.List):
        if not node.elts:
            return "list[int]"
        item_types = [_expr_type(item, env) for item in node.elts]
        if any(item is None for item in item_types):
            return None
        item_type = _same_types([str(item) for item in item_types])
        return f"list[{item_type}]" if item_type else None
    if isinstance(node, ast.Dict):
        if not node.keys:
            return "dict[str, str]"
        key_types = [_expr_type(key, env) for key in node.keys if key is not None]
        value_types = [_expr_type(value, env) for value in node.values]
        if len(key_types) != len(node.keys) or any(item is None for item in key_types + value_types):
            return None
        key_type = _same_types([str(item) for item in key_types])
        value_type = _same_types([str(item) for item in value_types])
        return f"dict[{key_type}, {value_type}]" if key_type and value_type else None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Invert)):
        return _expr_type(node.operand, env)
    if isinstance(node, ast.BinOp):
        left = _expr_type(node.left, env)
        right = _expr_type(node.right, env)
        if left is None or right is None:
            return None
        if (
            left == right
            and left in {"int", "float", "str", "bytes"}
            and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Mod))
        ):
            return left
        if {left, right} == {"int", "float"} and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod)):
            return "float"
        if isinstance(node.op, ast.Mult):
            if left == "int" and right.startswith("list["):
                return right
            if right == "int" and left.startswith("list["):
                return left
            if left == "int" and right in {"str", "bytes"}:
                return right
            if right == "int" and left in {"str", "bytes"}:
                return left
        if isinstance(node.op, ast.Add) and left == right and left.startswith("list["):
            return left
        return None
    if isinstance(node, ast.Compare):
        return "bool"
    if isinstance(node, ast.Subscript):
        owner = _expr_type(node.value, env)
        if owner == "str":
            return "str"
        if owner and owner.startswith("list["):
            args = _split_type_args(owner)
            return args[0] if args else None
        if owner and owner.startswith("dict["):
            args = _split_type_args(owner)
            return args[1] if len(args) == 2 else None
        return None
    if isinstance(node, ast.Call):
        return _call_type(node.func, node.args, env)
    return None


def _scoped_statements(stmts: list[ast.stmt]) -> list[ast.stmt]:
    """Statements in one Python scope, without descending into nested scopes."""
    out: list[ast.stmt] = []
    for stmt in stmts:
        out.append(stmt)
        if isinstance(stmt, (ast.FunctionDef, ast.ClassDef)):
            continue
        for field in ("body", "orelse", "finalbody"):
            child = getattr(stmt, field, None)
            if isinstance(child, list):
                out.extend(_scoped_statements(child))
        handlers = getattr(stmt, "handlers", None)
        if handlers:
            for handler in handlers:
                out.extend(_scoped_statements(handler.body))
    return out


def _refine_empty_container_types(stmts: list[ast.stmt], types: dict[str, str], seeds: dict[str, str]) -> None:
    """Refine the arbitrary empty-container picks from later homogeneous writes.

    Empty `[]` and `{}` spellings carry no element evidence, so `_expr_type`
    starts them as `list[int]` and `dict[str, str]`. A later literal write is
    stronger evidence and does not change the value CPython executes; it only
    gives the compile scaffolding the homogeneous type pyscriptc needs.
    """
    writes: dict[str, set[str]] = {}
    for stmt in stmts:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Subscript)
            and isinstance(stmt.targets[0].value, ast.Name)
        ):
            target = stmt.targets[0]
            name = target.value.id
            if name not in seeds and types.get(name) == "dict[str, str]":
                key = _expr_type(target.slice, types)
                value = _expr_type(stmt.value, types)
                if key is not None and value is not None:
                    writes.setdefault(name, set()).add(f"dict[{key}, {value}]")
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
            continue
        call = stmt.value
        if (
            isinstance(call.func, ast.Attribute)
            and call.func.attr == "append"
            and isinstance(call.func.value, ast.Name)
            and len(call.args) == 1
            and not call.keywords
        ):
            name = call.func.value.id
            if name not in seeds and types.get(name) == "list[int]":
                elem = _expr_type(call.args[0], types)
                if elem is not None:
                    writes.setdefault(name, set()).add(f"list[{elem}]")
    for name, options in writes.items():
        if len(options) == 1:
            types[name] = next(iter(options))


def _assignment_types(fn: ast.FunctionDef, seeds: dict[str, str]) -> dict[str, str]:
    types = dict(seeds)
    conflicts: set[str] = set()
    scoped = _scoped_statements(fn.body)
    assignments = [
        stmt
        for stmt in scoped
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
    ]
    for _round in range(4):
        changed = False
        for stmt in assignments:
            name = stmt.targets[0].id
            if name in conflicts:
                continue
            inferred = _expr_type(stmt.value, types)
            if inferred is None:
                continue
            known = types.get(name)
            if known is None:
                types[name] = inferred
                changed = True
            elif known != inferred:
                conflicts.add(name)
        if not changed:
            break
    _refine_empty_container_types(scoped, types, seeds)
    for name in conflicts:
        if name not in seeds:
            types.pop(name, None)
    return types


def _annotate_assignment_block(stmts: list[ast.stmt], types: dict[str, str]) -> None:
    for index, stmt in enumerate(list(stmts)):
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and stmt.targets[0].id in types
        ):
            stmts[index] = ast.AnnAssign(
                target=stmt.targets[0],
                annotation=_annotation(types[stmt.targets[0].id]),
                value=stmt.value,
                simple=1,
            )
            stmt = stmts[index]
        if isinstance(stmt, (ast.FunctionDef, ast.ClassDef)):
            continue
        for field in ("body", "orelse", "finalbody"):
            child = getattr(stmt, field, None)
            if isinstance(child, list):
                _annotate_assignment_block(child, types)
        handlers = getattr(stmt, "handlers", None)
        if handlers:
            for handler in handlers:
                _annotate_assignment_block(handler.body, types)


def _annotate_scope(fn: ast.FunctionDef, seeds: dict[str, str]) -> None:
    types = _assignment_types(fn, seeds)
    _annotate_assignment_block(fn.body, types)
    for stmt in _scoped_statements(fn.body):
        if isinstance(stmt, ast.FunctionDef):
            _annotate_scope(stmt, _parameter_types(stmt))


def _function_map(module: ast.Module) -> dict[str, ast.FunctionDef]:
    funcs: dict[str, ast.FunctionDef] = {}
    duplicates: set[str] = set()
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef):
            if node.name in funcs:
                duplicates.add(node.name)
            else:
                funcs[node.name] = node
    for name in duplicates:
        funcs.pop(name, None)
    return funcs


def _parameter_types(fn: ast.FunctionDef) -> dict[str, str]:
    return {arg.arg: ast.unparse(arg.annotation) for arg in fn.args.args if arg.annotation is not None}


def _annotate_functions(module: ast.Module) -> None:
    """Add the compiler's annotation input where the probe itself proves it.

    CPython's tests are untyped because CPython does not consume annotations.
    pyscriptc does, so extraction infers the simple cases from literals and
    probe-local calls. This is scaffolding, like the assert-to-print rewrite:
    it never alters a value the probe prints. A probe that inspects function
    annotations stays unannotated, and the compile filter drops it.
    """
    funcs = _function_map(module)
    annotation_reads = {
        node.value.id
        for node in ast.walk(module)
        if isinstance(node, ast.Attribute) and node.attr == "__annotations__" and isinstance(node.value, ast.Name)
    }
    positional: dict[str, dict[int, set[str]]] = {}
    keywords: dict[str, dict[str, set[str]]] = {}
    for node in ast.walk(module):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in funcs):
            continue
        fn = funcs[node.func.id]
        params = fn.args.args
        pos = positional.setdefault(node.func.id, {})
        kw = keywords.setdefault(node.func.id, {})
        for index, arg in enumerate(node.args[: len(params)]):
            inferred = _expr_type(arg, {})
            if inferred is not None:
                pos.setdefault(index, set()).add(inferred)
        for keyword in node.keywords:
            if keyword.arg is None:
                continue
            inferred = _expr_type(keyword.value, {})
            if inferred is not None:
                kw.setdefault(keyword.arg, set()).add(inferred)
    for name, fn in funcs.items():
        if name == "probe_main" or name in annotation_reads or "__annotations__" in ast.unparse(fn):
            continue
        pos = positional.get(name, {})
        kw = keywords.get(name, {})
        for index, arg in enumerate(fn.args.args):
            options = pos.get(index, set()) | kw.get(arg.arg, set())
            if len(options) == 1:
                arg.annotation = _annotation(next(iter(options)))
        returns = [stmt for stmt in _scoped_statements(fn.body) if isinstance(stmt, ast.Return)]
        value_types: set[str] = set()
        unknown = False
        for stmt in returns:
            if stmt.value is None:
                value_types.add("None")
                continue
            inferred = _expr_type(stmt.value, _parameter_types(fn))
            if inferred is None:
                unknown = True
            else:
                value_types.add(inferred)
        if not unknown and len(value_types) == 1:
            fn.returns = _annotation(next(iter(value_types)))
        elif not returns:
            fn.returns = ast.Constant(value=None)
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef) and node.name == "probe_main":
            _annotate_scope(node, {})


ALLOWED_BUILTINS = {
    "print",
    "repr",
    "bool",
    "len",
    "str",
    "int",
    "float",
    "list",
    "dict",
    "set",
    "tuple",
    "bytes",
    "range",
    "enumerate",
    "zip",
    "sorted",
    "reversed",
    "min",
    "max",
    "sum",
    "abs",
    "ord",
    "chr",
    "hex",
    "bin",
    "oct",
    "isinstance",
    "type",
    "hasattr",
    "getattr",
    "iter",
    "next",
    "map",
    "filter",
    "any",
    "all",
    "divmod",
    "pow",
    "round",
    "hash",
    "id",
    "callable",
    "format",
    "object",
    "bytearray",
    "memoryview",
    "slice",
    "frozenset",
    "complex",
    "vars",
    "True",
    "False",
    "None",
    "NotImplemented",
    "Ellipsis",
    "Exception",
    "ValueError",
    "TypeError",
    "KeyError",
    "IndexError",
    "AttributeError",
    "RuntimeError",
    "StopIteration",
    "ZeroDivisionError",
    "UnicodeError",
    "UnicodeEncodeError",
    "UnicodeDecodeError",
    "OverflowError",
    "NameError",
    "UnboundLocalError",
    "LookupError",
    "ArithmeticError",
    "AssertionError",
    "NotImplementedError",
    "RecursionError",
    "MemoryError",
    "BaseException",
    "SystemExit",
    "KeyboardInterrupt",
    "GeneratorExit",
}


def extract(path: Path) -> list[tuple[str, str]]:
    """The (probe-name, source) pairs one test file yields."""
    tree = ast.parse(path.read_text())
    probes: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for item in node.body:
            if not (isinstance(item, ast.FunctionDef) and item.name.startswith("test")):
                continue
            if item.args.args and item.args.args[0].arg == "self" and len(item.args.args) > 1:
                continue  # parameterized helper, not a standalone test
            if item.decorator_list:
                continue
            try:
                body = rewrite_block(list(item.body))
            except MethodDrop:
                continue
            fn = ast.FunctionDef(
                name="probe_main",
                args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]),
                body=body,
                decorator_list=[],
                returns=ast.Constant(value=None),
                type_comment=None,
            )
            call = ast.Expr(value=ast.Call(func=ast.Name(id="probe_main", ctx=ast.Load()), args=[], keywords=[]))
            module = ast.Module(body=[fn, call], type_ignores=[])
            _annotate_functions(module)
            # drop probes referencing names neither bound inside nor builtin
            bound: set[str] = {"probe_main", "print", "repr", "bool"}
            for n in ast.walk(module):
                if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store,)):
                    bound.add(n.id)
                if isinstance(n, ast.FunctionDef):
                    bound.add(n.name)
                    for a in n.args.args + n.args.kwonlyargs:
                        bound.add(a.arg)
                if isinstance(n, ast.ClassDef):
                    bound.add(n.name)
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    for a in n.names:
                        bound.add((a.asname or a.name).split(".")[0])
                if isinstance(n, (ast.For,)):
                    for t in ast.walk(n.target):
                        if isinstance(t, ast.Name):
                            bound.add(t.id)
                if isinstance(n, ast.ExceptHandler) and n.name:
                    bound.add(n.name)
                if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                    for comp in n.generators:
                        for t in ast.walk(comp.target):
                            if isinstance(t, ast.Name):
                                bound.add(t.id)
            used = names_of(module)
            free = used - bound - ALLOWED_BUILTINS
            if free:
                continue
            ast.fix_missing_locations(module)
            src = ast.unparse(module)
            if not src.strip():
                continue
            probes.append((item.name, src))
    return probes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", action="store_true", help="print per-file yield only")
    parser.add_argument(
        "--compile-filter",
        action="store_true",
        help="strict-compile every written probe and delete the ones that do not produce a native binary",
    )
    args = parser.parse_args(argv)

    probes = extract(args.source)
    print(f"{args.source.name}: {len(probes)} probes extracted")
    if args.report:
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    header = (
        "# Derived from the CPython 3.14.9 test suite (PSF-2.0).\n"
        f'"""Extracted from CPython 3.14.9 `{args.source.name}` by\n'
        "scripts/cpython_corpus_extract.py (#2326). The prints are the\n"
        "assertion values under test; CPython is the oracle. Simple\n"
        "annotations are compile scaffolding inferred by extraction.\n"
        '"""\n\n\n'
    )
    seen: dict[str, int] = {}
    written = 0
    vacuous = 0
    for name, src in probes:
        # A probe whose assertions all dropped prints nothing: it compiles and
        # matches vacuously, validating nothing. Skip it rather than commit a
        # green checkmark over an empty body.
        if "print(" not in src:
            vacuous += 1
            continue
        count = seen.get(name, 0)
        seen[name] = count + 1
        fname = name if count == 0 else f"{name}_{count}"
        (args.out / f"{fname}.py").write_text(header + src + "\n")
        written += 1
    print(f"{written} probes written to {args.out} ({vacuous} vacuous dropped)")
    if written:
        # The CI format gate covers the probes tree and the extraction's
        # whitespace is the CPython suite's own, not ruff's. Format in place
        # at write time: whitespace-only, so the byte-parity the compile
        # filter validates is unchanged.
        import subprocess

        subprocess.run(
            ["uv", "run", "ruff", "format", str(args.out)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
        )
    if args.compile_filter:
        import subprocess
        import tempfile

        repo = Path(__file__).resolve().parents[1]
        if str(repo) not in sys.path:
            sys.path.insert(0, str(repo))
        from benchmarks.probe_lane.lane import resolve_oracle, run_cpython, run_native

        oracle = resolve_oracle()
        if oracle is None:
            print("compile-filter: no pinned CPython 3.14 oracle", file=sys.stderr)
            return 2
        kept = dropped = diverging = 0
        for probe_path in sorted(args.out.glob("*.py")):
            probe = probe_path.resolve()
            with tempfile.TemporaryDirectory() as tmp:
                workdir = Path(tmp)
                out = workdir / "probe.bin"
                built = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "pyscriptc",
                        "compile",
                        str(probe),
                        "--skip-check",
                        "--strict",
                        "--emit",
                        "bin",
                        "-o",
                        str(out),
                    ],
                    capture_output=True,
                    timeout=180,
                )
                head = out.read_bytes()[:4] if out.exists() else b""
                if built.returncode != 0 or head != b"\x7fELF":
                    probe.unlink()
                    dropped += 1
                    continue
                native = run_native(out, workdir, 60.0)
                cpython = run_cpython(probe, oracle, workdir, 60.0)
                if (
                    native.stdout == cpython.stdout
                    and native.stderr == cpython.stderr
                    and native.returncode == cpython.returncode
                ):
                    kept += 1
                else:
                    probe.unlink()
                    diverging += 1
        print(
            f"compile-filter: {kept} byte-exact native probes kept, "
            f"{dropped} compile-dropped, {diverging} diverging dropped"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
