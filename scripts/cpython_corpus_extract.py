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
  imports the subset cannot compile would all fence anyway.

The output is one probe per method under `probes/cpython/<source>/`. The
probes are then compile-filtered: whatever the current compiler refuses is
dropped rather than committed, so the committed corpus is green or a
ledger entry by construction.

    uv run python scripts/cpython_corpus_extract.py \
        --source /tmp/cpython-tests/test_str.py --out probes/cpython/test_str

With `--compile-filter` every written probe is strict-compiled after
extraction and whatever does not produce a native binary is deleted: the
committed corpus measures the native plane by construction, never the
island (an island-routed probe compares CPython against itself and
validates nothing). The filter is the same compile the probe lane runs
for the corpus, so a probe committed here cannot surprise the lane.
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
        orelse = rewrite_block(stmt.orelse)
        stmt.body = body
        stmt.orelse = orelse
        return [stmt]
    if isinstance(stmt, ast.For):
        body = rewrite_block(stmt.body)
        orelse = rewrite_block(stmt.orelse)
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
        orelse = rewrite_block(stmt.orelse)
        finalbody = rewrite_block(stmt.finalbody)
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
        "assertion values under test; CPython is the oracle.\n"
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

        kept = dropped = 0
        for probe in sorted(args.out.glob("*.py")):
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "probe.bin"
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
                if built.returncode == 0 and head == b"\x7fELF":
                    kept += 1
                else:
                    probe.unlink()
                    dropped += 1
        print(f"compile-filter: {kept} native-compiling probes kept, {dropped} dropped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
