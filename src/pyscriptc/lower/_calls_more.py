"""Wave-call lowering, split verbatim from `lower._calls`.

`CallsMoreMixin` holds the wave-call family the queued-module dispatch
reaches for: the `math` rows (`_math_call`, `_math_gcd`, `_math_isclose`),
the fixed-spec wave call (`_fixed_call` with `_expect_wave`), the `json`
family (`_json_loads`, `_json_load`, `_json_dump`, `_json_dumps`,
`_json_dumps_flags`, `_json_type`) and the `struct` row (`_struct_call`).
`CallsMixin` composes it the way `StdlibDispatchMixin` composes
`StdlibBindMixin`, so every method stays reachable as `self._math_call(...)`
and friends. The module-level helpers the family needs (`_const_float_text`,
`_const_text`, `_capturing_groups`, `_struct_arg_kinds`, `_ASCII_SPACE`,
`_FLOAT_WORDS`) and the type-spelling helpers it reads (`_type_name`,
`_t_leaf`, `_t_list`, `_t_class`) moved with it, so nothing here
back-imports `lower._calls`. Every body below is the code that lived in
`lower._calls`, unchanged: the IR and diagnostics are byte-identical.
"""

from __future__ import annotations

import ast
import struct
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.ir import types_equal
from pyscriptc.lower._core import (
    _assign,
    _const_none,
    _const_str,
    _mk_span,
    _mk_type,
    _name,
    _node_type,
    _node_type_kind,
    _show,
    _type_kind,
)
from pyscriptc.lower._stdlib_shared import _mod_call
from pyscriptc.reflection import kwargs_call_note
from pyscriptc.stdlib_queue import math_function
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.tirserde import dict_to_node, dict_to_type


class CallsMoreMixin:
    def _math_call(self, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
        spec = math_function(attr)
        if spec is None:
            self.fail(node, "PS2001", f"math.{attr} is not in the lowered subset of math")
        if len(node.args) != len(tacc(spec, "params")):
            self.fail(node, "PS2003", f"math.{attr} expects {len(tacc(spec, 'params'))} argument(s)")
        args = []
        for arg_node, want in zip(node.args, tacc(spec, "params"), strict=True):
            arg = self._expr(arg_node)
            if _type_kind(want) == "float" and _node_type_kind(arg) == "int":
                if attr in {"floor", "ceil", "trunc"}:
                    # CPython's `math.floor(3)` is 3, an int: the argument
                    # passes through unchanged, so a value past 2**53 keeps
                    # every digit.
                    args.append(arg)
                    continue
                arg = _ir.cast("int_to_float", dict_to_node(arg), _ir.t_leaf("float"), _mk_span(span))
            if not types_equal(tacc(arg, "type"), want):
                self.fail(node, "PS1003", f"math.{attr} argument is {_show(tacc(arg, 'type'))}, expected {_show(want)}")
            args.append(arg)
        if attr in {"floor", "ceil", "trunc"} and _node_type_kind(args[0]) == "int":
            return args[0]
        return _mod_call("math", attr, args, tacc(spec, "return"), span)

    def _math_fenced(self, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
        """The deliberately fenced tail: named for the issue (#493) row."""
        self.fail(node, "PS2001", f"math.{attr} is not in the lowered subset of math")

    def _math_rest_call(self, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
        """The #493 tail: the float helpers and the two-sequence rows."""
        if attr == "dist":
            return self._math_two_seq(node, span, attr, _t_leaf("float"), f"ps_math_{attr}")
        if attr == "sumprod":
            return self._math_sumprod(node, span)
        if attr in {"modf", "frexp"}:
            return self._math_pair_call(node, span, attr)
        if attr in {"ulp", "expm1", "log1p"}:
            if len(node.args) != 1:
                self.fail(node, "PS2003", f"math.{attr} expects 1 argument(s)")
            first = self._expr(node.args[0])
            if _node_type_kind(first) == "int":
                first = _ir.cast("int_to_float", dict_to_node(first), _ir.t_leaf("float"), _mk_span(span))
            if _node_type_kind(first) != "float":
                self.fail(node, "PS1003", f"math.{attr} argument is {_show(tacc(first, 'type'))}, expected float")
            return self._abi_call("math", attr, [first], _t_leaf("float"), f"ps_math_{attr}", span)
        want_n = 3 if attr == "fma" else 2
        if len(node.args) != want_n:
            self.fail(node, "PS2003", f"math.{attr} expects {want_n} argument(s)")
        first = self._expr(node.args[0])
        if _node_type_kind(first) == "int":
            first = _ir.cast("int_to_float", dict_to_node(first), _ir.t_leaf("float"), _mk_span(span))
        if _node_type_kind(first) != "float":
            self.fail(node, "PS1003", f"math.{attr} argument is {_show(tacc(first, 'type'))}, expected float")
        if attr == "ldexp":
            second = self._expr(node.args[1])
            if _node_type_kind(second) != "int":
                self.fail(node, "PS1003", f"math.ldexp argument is {_show(tacc(second, 'type'))}, expected int")
            return self._abi_call("math", "ldexp", [first, second], _t_leaf("float"), "ps_math_ldexp", span)
        rest = [first]
        for arg_node in node.args[1:]:
            arg = self._expr(arg_node)
            if _node_type_kind(arg) == "int":
                arg = _ir.cast("int_to_float", dict_to_node(arg), _ir.t_leaf("float"), _mk_span(span))
            if _node_type_kind(arg) != "float":
                self.fail(node, "PS1003", f"math.{attr} argument is {_show(tacc(arg, 'type'))}, expected float")
            rest.append(arg)
        return self._abi_call("math", attr, rest, _t_leaf("float"), f"ps_math_{attr}", span)

    def _math_pair_call(self, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
        """`modf`/`frexp`: two scalar runtime halves materialized as a tuple."""
        if len(node.args) != 1:
            self.fail(node, "PS2003", f"math.{attr} expects 1 argument(s)")
        arg = self._expr(node.args[0])
        if _node_type_kind(arg) == "int":
            arg = _ir.cast("int_to_float", dict_to_node(arg), _ir.t_leaf("float"), _mk_span(span))
        if _node_type_kind(arg) != "float":
            self.fail(node, "PS1003", f"math.{attr} argument is {_show(tacc(arg, 'type'))}, expected float")
        first = self._abi_call("math", f"{attr}.first", [arg], _t_leaf("float"), f"ps_math_{attr}_first", span)
        second_kind = "int" if attr == "frexp" else "float"
        second = self._abi_call("math", f"{attr}.second", [arg], _t_leaf(second_kind), f"ps_math_{attr}_second", span)
        return self._materialize_tuple([first, second], span, node)

    def _math_two_seq(
        self, node: ast.Call, span: dict[str, Any], attr: str, ret: dict[str, Any], symbol: str
    ) -> dict[str, Any]:
        args = []
        kinds = []
        for arg_node in node.args:
            arg = self._expr(arg_node)
            typ = _node_type(arg)
            if _type_kind(typ) != "list" or _type_kind(tget(typ, "elem", {})) not in {"int", "float"}:
                self.fail(node, "PS2003", f"math.{attr} takes lists of int or float")
            args.append(arg)
            kinds.append(_type_kind(tacc(typ, "elem")))
        if kinds[0] != kinds[1]:
            self.fail(node, "PS2003", f"math.{attr} takes two lists of the same element kind")
        return self._abi_call("math", attr, args, ret, f"{symbol}_i64" if kinds[0] == "int" else f"{symbol}_f64", span)

    def _math_sumprod(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`sumprod(p, q)`: extended precision, int path preserved (i64)."""
        if len(node.args) != 2:
            self.fail(node, "PS2003", "math.sumprod expects 2 argument(s)")
        args = []
        kinds = []
        for arg_node in node.args:
            arg = self._expr(arg_node)
            typ = _node_type(arg)
            if _type_kind(typ) != "list" or _type_kind(tget(typ, "elem", {})) not in {"int", "float"}:
                self.fail(node, "PS2003", "math.sumprod takes lists of int or float")
            args.append(arg)
            kinds.append(_type_kind(tacc(typ, "elem")))
        if kinds[0] != kinds[1]:
            self.fail(node, "PS2003", "math.sumprod takes two lists of the same element kind")
        if kinds[0] == "int":
            return self._abi_call("math", "sumprod", args, _t_leaf("int"), "ps_math_sumprod_i64", span)
        return self._abi_call("math", "sumprod", args, _t_leaf("float"), "ps_math_sumprod_f64", span)

    def _math_log_call(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`log(x)` and `log(x, base)`: the base form divides the two logs.

        CPython's `math.log(x, base)` is `log(x) / log(base)`, so the base
        form inherits the positive-input check on both sides.
        """
        if len(node.args) == 1:
            return self._math_call(node, span, "log")
        if len(node.args) != 2:
            self.fail(node, "PS2003", "math.log expects 1 or 2 argument(s)")
        args = []
        for arg_node in node.args:
            arg = self._expr(arg_node)
            if _node_type_kind(arg) == "int":
                arg = _ir.cast("int_to_float", dict_to_node(arg), _ir.t_leaf("float"), _mk_span(span))
            if _node_type_kind(arg) != "float":
                self.fail(node, "PS1003", f"math.log argument is {_show(tacc(arg, 'type'))}, expected float")
            args.append(arg)
        return self._abi_call("math", "log", args, _t_leaf("float"), "ps_math_log_base", span)

    def _math_list_elem(self, node: ast.Call, span: dict[str, Any], attr: str) -> tuple[dict[str, Any], str]:
        """The one list argument of `fsum`/`prod`, with its element kind."""
        if len(node.args) != 1:
            self.fail(node, "PS2003", f"math.{attr} expects 1 argument(s)")
        arg = self._expr(node.args[0])
        typ = _node_type(arg)
        if _type_kind(typ) != "list":
            self.fail(node, "PS2003", f"math.{attr} takes a list of int or float")
        return arg, _type_kind(tacc(typ, "elem"))

    def _math_fsum(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`fsum(xs)`: the exact partials sum over a list of numbers."""
        arg, elem = self._math_list_elem(node, span, "fsum")
        if elem == "int":
            symbol = "ps_math_fsum_i64"
        elif elem == "float":
            symbol = "ps_math_fsum_f64"
        else:
            self.fail(node, "PS2003", "math.fsum takes a list of int or float")
        return self._abi_call("math", "fsum", [arg], _t_leaf("float"), symbol, span)

    def _math_prod(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`prod(xs)`: the product of a list. An int list keeps the int type."""
        arg, elem = self._math_list_elem(node, span, "prod")
        if elem == "int":
            return self._abi_call("math", "prod", [arg], _t_leaf("int"), "ps_math_prod_i64", span)
        if elem == "float":
            return self._abi_call("math", "prod", [arg], _t_leaf("float"), "ps_math_prod_f64", span)
        self.fail(node, "PS2003", "math.prod takes a list of int or float")

    def _math_int_call(self, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
        """`factorial(n)`, `lcm(a, b)`, `comb(n, k)`, `perm(n, k)` and
        `isqrt(n)`: the int helpers lower like gcd does."""
        arity = {"factorial": 1, "lcm": 2, "comb": 2, "perm": 2, "isqrt": 1}[attr]
        if len(node.args) != arity:
            self.fail(node, "PS2003", f"math.{attr} expects {arity} argument(s)")
        args = [self._expr(arg_node) for arg_node in node.args]
        for arg in args:
            if _node_type_kind(arg) != "int":
                self.fail(node, "PS1003", f"math.{attr} argument is {_show(tacc(arg, 'type'))}, expected int")
        return self._abi_call("math", attr, args, _t_leaf("int"), f"ps_math_{attr}", span)

    def _math_gcd(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        if len(node.args) != 2:
            self.fail(node, "PS2003", "math.gcd expects 2 argument(s)")
        args = [self._expr(arg_node) for arg_node in node.args]
        for arg in args:
            if _node_type_kind(arg) != "int":
                self.fail(node, "PS1003", f"math.gcd argument is {_show(tacc(arg, 'type'))}, expected int")
        return self._abi_call("math", "gcd", args, _t_leaf("int"), "ps_math_gcd", span)

    def _math_isclose(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`math.isclose(a, b, *, rel_tol=1e-09, abs_tol=0.0)`: the tolerances are keyword-only."""

        if len(node.args) != 2:
            self.fail(node, "PS2003", "math.isclose expects 2 positional argument(s)")
        given: dict[str, ast.expr] = {}
        for keyword in node.keywords:
            if keyword.arg not in {"rel_tol", "abs_tol"} or keyword.arg in given:
                self.fail(node, "PS2003", "math.isclose takes only rel_tol and abs_tol keywords")
            given[keyword.arg] = keyword.value
        defaults = {"rel_tol": "1e-09", "abs_tol": "0.0"}
        args = []
        for arg_node in [*node.args, *(given.get(name) for name in defaults)]:
            if arg_node is None:
                args.append(None)
                continue
            arg = self._expr(arg_node)
            if _node_type_kind(arg) == "int":
                arg = _ir.cast("int_to_float", dict_to_node(arg), _ir.t_leaf("float"), _mk_span(span))
            if _node_type_kind(arg) != "float":
                self.fail(node, "PS1003", f"math.isclose argument is {_show(tacc(arg, 'type'))}, expected float")
            args.append(arg)
        for index, name in enumerate(defaults, start=2):
            if args[index] is None:
                tset(args, index, _const_float_text(defaults[name], span))
        return self._abi_call("math", "isclose", args, _t_leaf("bool"), "ps_math_isclose", span)

    def _fixed_call(
        self, node: ast.Call, span: dict[str, Any], module: str, attr: str, spec: dict[str, Any]
    ) -> dict[str, Any]:
        params: list[dict[str, Any]] = tacc(spec, "params")
        names: list[str] | None = tget(spec, "names")
        minimum = int(tget(spec, "min", len(params)))
        if names:
            named: list[dict[str, Any]] = []
            defaults: list[str] = tget(spec, "defaults", [])
            for index, want in enumerate(params):
                param: dict[str, Any] = {"name": names[index], "type": want}
                if index >= minimum:
                    default = defaults[index - minimum]
                    tset(param, "default", _ir.const_node(_ir.P_STR, default, _mk_type(want), _mk_span(span)))
                named.append(param)
            args = self._fill_args(node, named, f"{module}.{attr}")
            expr = _mod_call(module, attr, args, tacc(spec, "return"), span)
            if thas(spec, "symbol"):
                tset(expr, "symbol", tacc(spec, "symbol"))
            return expr
        if node.keywords:
            self.fail(node, "PS2003", "keyword arguments are not lowered")
        if len(node.args) < minimum or len(node.args) > len(params):
            self.fail(node, "PS2003", f"{module}.{attr} expects {minimum} argument(s)")
        args: list[dict[str, Any]] = []
        defaults: list[str] = tget(spec, "defaults", [])
        for index, want in enumerate(params):
            if index >= len(node.args):
                default = defaults[index - minimum]
                args.append(_const_str(str(default), span))
                continue
            arg = self._expr(node.args[index])
            if _type_kind(want) == "float" and _node_type_kind(arg) == "int":
                # CPython's C rows read the double with PyFloat_AsDouble,
                # which takes any int: the i64 spelling must widen or the
                # callee reads register garbage (issue #2449).
                arg = _ir.cast("int_to_float", dict_to_node(arg), _ir.t_leaf("float"), _mk_span(span))
            self._expect_wave(node, tacc(arg, "type"), want, f"{module}.{attr}")
            args.append(arg)
        expr = _mod_call(module, attr, args, tacc(spec, "return"), span)
        if thas(spec, "symbol"):
            self.mobile_symbol_guard(node, tacc(spec, "symbol"))
            tset(expr, "symbol", tacc(spec, "symbol"))
        return expr

    def _expect_wave(self, node: ast.AST, got: dict[str, Any], want: dict[str, Any], what: str) -> None:
        if _type_kind(want) == "buf":
            if _type_kind(got) not in {"str", "bytes"}:
                self.fail(node, "PS1003", f"{what} argument is {_show(got)}, expected str or bytes")
            return
        if not types_equal(got, want):
            self.fail(node, "PS1003", f"{what} argument is {_show(got)}, expected {_show(want)}")

    def _parse_call(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`parse(Model, text)` — the explicit typed-parse spelling.

        The compile-native layer's honest shape: the model type is an
        ordinary first argument the compiler resolves statically, not an
        annotation binding CPython semantics cannot see. Under CPython the
        same call runs the pure-Python hydrate in the pyscriptc package;
        the compiler lowers it through the same machinery the json codec's
        typed parse uses, so the wire semantics are one contract.

        Validators travel with the parse, not the assignment: the value is
        the same whether it lands in a variable, feeds a call or stands as
        a bare expression, so a validated model parses into a prelude temp
        and the `AfterValidator` weave runs before the temp answers as the
        expression value.
        """
        if node.keywords:
            self.fail(node, "PS2003", "parse takes positional arguments only")
        if len(node.args) != 2:
            self.fail(node, "PS2003", "parse expects 2 argument(s): the model class and the document")
        model_arg = node.args[0]
        list_root = (
            isinstance(model_arg, ast.Subscript)
            and isinstance(model_arg.value, ast.Name)
            and model_arg.value.id == "list"
        )
        if not isinstance(model_arg, ast.Name) and not list_root:
            self.fail(
                node,
                "PS2002",
                "parse model is a bare class name or list[Model]; a computed type token is not lowered",
            )
        expect = self._annotation(model_arg)
        probe = expect
        if _type_kind(probe) == "list" and not tget(probe, "optional"):
            probe = tget(probe, "elem") or {}
        if tget(probe, "optional"):
            probe = tget(probe, "elem") or {}
        scalar_root = _type_kind(probe) in {"int", "str", "float", "bool"}
        if not scalar_root and (_type_kind(probe) != "class" or (_type_kind(expect) != "class" and not list_root)):
            self.fail(
                node,
                "PS1003",
                "parse model is " + _show(expect) + ", expected a dataclass-shaped model class, "
                "a scalar, or a list of one",
            )
        expect = self._json_codec_type(expect)
        self._json_type(node, expect, "parse", root=True)
        text = self._expr(node.args[1])
        if _node_type_kind(text) not in {"str", "bytes"}:
            self.fail(node, "PS1003", "parse document is " + _show(tacc(text, "type")) + ", expected str or bytes")
        parse = _mod_call("json", "loads", [text], expect, span)
        named = expect
        if _type_kind(named) == "list" and not tget(named, "optional"):
            named = tget(named, "elem") or {}
        record = self.classes.get(str(tget(named, "name") or "")) if _type_kind(named) == "class" else None
        validated = False
        for field in tget(record or {}, "fields", []):
            for entry in tget(field, "annotated") or []:
                if isinstance(entry, dict) and str(tget(entry, "name") or "").rsplit(".", 1)[-1] == "AfterValidator":
                    validated = True
        if not validated:
            return parse
        temp = self._temp("tlmodel")
        tset(self.locals, temp, expect)
        self.prelude.append(_assign(temp, parse, span))
        for woven in self._json_validator_weave(temp, parse, node):
            self.prelude.append(woven)
        return _name(temp, expect, span)

    def _dump_call(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`dump(model)` — the explicit model-writer spelling.

        json.dumps of a dataclass instance is a TypeError under CPython, so
        the compile-native writer spells explicitly; the same call runs the
        pure-Python serializer in the pyscriptc package interpreted, and
        both answer byte-identical text off the one table.
        """
        if len(node.args) != 1:
            self.fail(node, "PS2003", "dump expects 1 argument(s): the model instance")
        arg = self._expr(node.args[0])
        probe = tacc(arg, "type")
        if _type_kind(probe) == "list" and not tget(probe, "optional"):
            probe = tget(probe, "elem") or {}
        if tget(probe, "optional"):
            probe = tget(probe, "elem") or {}
        if _type_kind(probe) not in {"class", "int", "str", "float", "bool"}:
            self.fail(
                node,
                "PS1003",
                "dump argument is "
                + _show(tacc(arg, "type"))
                + ", expected a model instance, a scalar, or a list of one",
            )
        self._json_type(node, tacc(arg, "type"), "dump", root=True)
        expr = _mod_call("json", "dumps", [arg], _t_leaf("str"), span)
        filters = self._dump_filters(node, tacc(arg, "type"))
        if filters is not None:
            exclude, include, exclude_none = filters
            if exclude:
                tset(expr, "json_exclude", sorted(exclude))
            if include:
                tset(expr, "json_include", sorted(include))
            if exclude_none:
                tset(expr, "json_exclude_none", True)
        return expr

    def _dump_filters(self, node: ast.Call, typ: dict[str, Any]) -> tuple[frozenset[str], frozenset[str], bool] | None:
        """The model_dump-shaped filter keywords of dump.

        `exclude` and `include` are constant sets of python-side field
        names - pydantic's own vocabulary - and `exclude_none` a True/False
        literal. Everything is compile-time constant: the compiled writer
        walks a static field table, so a dynamic filter set has no meaning
        the table could answer. pydantic's nested-dict filter shapes are
        outside the slice; the flat form is what real config/wire shapes
        use. A non-model argument has no fields to filter, so the keywords
        fence there regardless of their value."""
        if not node.keywords:
            return None
        probe = typ
        if _type_kind(probe) == "list" and not tget(probe, "optional"):
            probe = tget(probe, "elem") or {}
        if tget(probe, "optional"):
            probe = tget(probe, "elem") or {}
        record = self.classes.get(str(tget(probe, "name") or "")) if _type_kind(probe) == "class" else None
        field_names = {str(tget(field, "name") or "") for field in tget(record or {}, "fields", [])}
        exclude: frozenset[str] = frozenset()
        include: frozenset[str] = frozenset()
        exclude_none = False
        for keyword in node.keywords:
            if keyword.arg not in {"exclude", "include", "exclude_none"}:
                self.fail(keyword.value, "PS2003", f"dump keyword {keyword.arg} is not lowered")
            if keyword.arg == "exclude_none":
                if not (isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, bool)):
                    self.fail(keyword.value, "PS2003", "dump exclude_none takes a True or False literal")
                exclude_none = bool(keyword.value.value)
                continue
            names = self._const_str_set(keyword.value)
            if names is None:
                self.fail(keyword.value, "PS2003", f"dump {keyword.arg} takes a constant set of field names")
            if not field_names:
                self.fail(keyword.value, "PS2003", f"dump {keyword.arg} filters a model, not a scalar or list root")
            unknown = names - field_names
            if unknown:
                self.fail(
                    keyword.value,
                    "PS2003",
                    f"dump {keyword.arg} names {sorted(unknown)[0]}, "
                    + f"which is not a field of {tget(probe, 'name')}",
                )
            if keyword.arg == "exclude":
                exclude = names
            else:
                include = names
        return exclude, include, exclude_none

    def _const_str_set(self, value: ast.AST) -> frozenset[str] | None:
        """A constant set/frozenset/list/tuple of str literals, or None."""
        items: list[ast.AST] = []
        if isinstance(value, (ast.Set, ast.List, ast.Tuple)):
            items = list(value.elts)
        elif (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "frozenset"
            and len(value.args) == 1
            and isinstance(value.args[0], (ast.Set, ast.List, ast.Tuple))
        ):
            items = list(value.args[0].elts)
        else:
            return None
        names: set[str] = set()
        for item in items:
            if not (isinstance(item, ast.Constant) and isinstance(item.value, str)):
                return None
            names.add(item.value)
        return frozenset(names)

    def _json_plain_expect(self, node: ast.AST, expect: dict[str, Any] | None, what: str) -> dict[str, Any]:
        """The strict-subset codec result: the class-annotation magic is gone.

        `x: Model = json.loads(text)` was the one construct CPython semantics
        cannot see - the annotation binding has no runtime meaning interpreted,
        so the compiler cannot honor it without diverging. The explicit
        `parse(Model, text)` spelling carries the type as an ordinary
        argument instead. A class root (or a root list of models) reaching a
        plain codec therefore fences with the migration spelled out; every
        other annotation keeps the compiler's ordinary static trust.
        """
        if expect is None:
            return {"kind": "dynval"}
        expect = self._json_codec_type(expect)
        root = expect
        if _type_kind(root) == "list" and not tget(root, "optional"):
            root = tget(root, "elem") or {}
        if _type_kind(root) == "class" and not tget(root, "optional"):
            bare = str(tget(root, "name") or "Model")
            name = f"list[{bare}]" if _type_kind(expect) == "list" and not tget(expect, "optional") else bare
            self.fail(
                node,
                "PS2002",
                f"{what} no longer parses under a class annotation (strict-subset revert); "
                f"spell it parse({name}, text) from the pyscriptc package",
            )
        return expect

    def _json_plain_write_gate(self, node: ast.AST, typ: dict[str, Any], what: str) -> None:
        """The write side of the revert: `json.dumps(model)` is a TypeError
        under CPython, so a model instance reaching the plain codec fences
        with the dump migration spelled out. The advice is honest only
        when the class is a dataclass-shaped model; a plain class keeps the
        ordinary fence, since dump would not lower it either."""
        root = typ
        if _type_kind(root) == "list" and not tget(root, "optional"):
            root = tget(root, "elem") or {}
        if (
            _type_kind(root) == "class"
            and not tget(root, "optional")
            and str(tget(root, "name") or "") not in {"TextIO", "BytesIO"}
        ):
            name = str(tget(root, "name") or "")
            info = self.classes.get(name) or {}
            if tget(info, "generated_init") != "dataclass":
                self.fail(node, "PS2001", f"{what} does not lower {name}")
            self.fail(
                node,
                "PS2002",
                f"{what} of a model is a TypeError under CPython (strict-subset revert); "
                "spell it dump(model) from the pyscriptc package",
            )

    def _json_loads(self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        if len(node.args) != 1:
            self.fail(node, "PS2003", "json.loads expects 1 argument(s)")
        # JSON's own product is the closed dynamic sum: object, array, string,
        # number, bool and null. An unannotated or Any-typed result is therefore
        # not an unknown compiler slot here; it is precisely the tagged dynamic
        # value, which isinstance can narrow at the use site.
        expect = self._json_plain_expect(node, expect, "json.loads")
        self._json_type(node, expect, "json.loads", root=True)
        arg = self._expr(node.args[0])
        kind = _node_type_kind(arg)
        if kind not in {"str", "bytes"}:
            self.fail(node, "PS1003", "json.loads argument is " + _show(tacc(arg, "type")) + ", expected str or bytes")
        return _mod_call("json", "loads", [arg], expect, span)

    def _json_load(self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        """`json.load(fp)` reads the whole handle and reuses the loads path.

        The lowering reads the file through the TextIO/BytesIO row the same
        way `f.read()` lowers, then feeds the text to `ps_json_loads` with
        the result annotation. A CPython `JSONDecodeError` stays the runtime
        ValueError the loads path raises (divergence 10).
        """
        self._reject_keywords(node)
        if len(node.args) != 1:
            self.fail(node, "PS2003", "json.load expects 1 argument(s)")
        expect = self._json_plain_expect(node, expect, "json.load")
        self._json_type(node, expect, "json.load", root=True)
        handle = self._expr(node.args[0])
        if _node_type_kind(handle) != "class" or _type_name(tacc(handle, "type")) not in {"TextIO", "BytesIO"}:
            self.fail(node, "PS1003", "json.load argument is a file handle (TextIO or BytesIO)")
        kind = _t_leaf("bytes") if tacc(tacc(handle, "type"), "name") == "BytesIO" else _t_leaf("str")
        text = self._abi_call("io", "read", [handle], kind, "ps_io_read", span)
        return _mod_call("json", "loads", [text], expect, span)

    def _json_dump(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`json.dump(obj, fp)` serializes the value and writes the handle.

        The value goes through the same annotation-checked `json.dumps` path
        (the closed `indent`/`sort_keys`/`ensure_ascii`/compact-`separators`
        keyword set), then the
        text is written through the TextIO/BytesIO row the `f.write()`
        lowering uses. The handle is the second positional argument, like
        CPython.
        """
        if len(node.args) != 2:
            self.fail(node, "PS2003", "json.dump expects 2 argument(s)")
        arg = self._expr(node.args[0])
        self._json_plain_write_gate(node, tacc(arg, "type"), "json.dump")
        self._json_type(node, tacc(arg, "type"), "json.dump", root=True)
        handle = self._expr(node.args[1])
        if _node_type_kind(handle) != "class" or _type_name(tacc(handle, "type")) not in {"TextIO", "BytesIO"}:
            self.fail(node, "PS1003", "json.dump argument is a file handle (TextIO or BytesIO)")
        text = _mod_call("json", "dumps", [arg], _t_leaf("str"), span)
        flags = self._json_dumps_flags(node)
        if flags:
            tset(text, "json_flags", flags)
        write = self._abi_call("io", "write", [handle, text], _t_leaf("int"), "ps_io_write", span)
        self.prelude.append(_ir.expr_stmt(dict_to_node(write), _mk_span(span)))
        return _const_none(span)

    def _json_dumps(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        if len(node.args) != 1:
            self.fail(node, "PS2003", "json.dumps expects 1 argument(s)")
        arg = self._expr(node.args[0])
        self._json_plain_write_gate(node, tacc(arg, "type"), "json.dumps")
        self._json_type(node, tacc(arg, "type"), "json.dumps", root=True)
        expr = _mod_call("json", "dumps", [arg], _t_leaf("str"), span)
        flags = self._json_dumps_flags(node)
        if flags:
            if _node_type_kind(arg) == "class":
                self.fail(node, "PS2002", "json.dumps options on a model are not lowered (issue #1666)")
            tset(expr, "json_flags", flags)
        return expr

    def _json_dumps_flags(self, node: ast.Call) -> int:
        """The dumps options: bit 0 sorts the keys, bits 8-15 the indent,
        bit 16 drops the separator spaces, bit 17 writes the non-ASCII
        text raw, and bit 18 keeps the colon compact under an indent.

        The closed set is `indent`, `sort_keys`, `ensure_ascii`, and the
        exact compact spelling `separators=(",", ":")`; the other CPython
        options and custom separator strings stay fenced. `ensure_ascii=False`
        (issue #495) writes the text raw as UTF-8 where the default escapes
        it as the `\\uXXXX` sequence CPython writes.
        """
        flags = 0
        for keyword in node.keywords:
            if keyword.arg is None:
                self.fail(node, "PS2002", kwargs_call_note())
            name = keyword.arg
            if name == "indent":
                value = keyword.value
                if (
                    not isinstance(value, ast.Constant)
                    or not isinstance(value.value, int)
                    or isinstance(value.value, bool)
                    or value.value < 0
                    or value.value > 255
                ):
                    self.fail(node, "PS2003", "json.dumps indent is an int constant")
                flags |= value.value << 8
            elif name == "sort_keys":
                if not isinstance(keyword.value, ast.Constant) or not isinstance(keyword.value.value, bool):
                    self.fail(node, "PS2003", "json.dumps sort_keys is a bool constant")
                if keyword.value.value:
                    flags |= 1
            elif name == "ensure_ascii":
                if not isinstance(keyword.value, ast.Constant) or not isinstance(keyword.value.value, bool):
                    self.fail(node, "PS2003", "json.dumps ensure_ascii is a bool constant")
                if not keyword.value.value:
                    flags |= 0x20000
            elif name == "separators":
                value = keyword.value
                if (
                    not isinstance(value, ast.Tuple)
                    or len(value.elts) != 2
                    or not all(isinstance(part, ast.Constant) for part in value.elts)
                    or [part.value for part in value.elts if isinstance(part, ast.Constant)] != [",", ":"]
                ):
                    self.fail(node, "PS2003", "json.dumps separators is the exact constant tuple (',', ':')")
                flags |= 0x10000 | 0x40000
            else:
                self.fail(node, "PS2003", f"json.dumps keyword {name} is not lowered")
        return flags

    def _json_codec_type(self, typ: dict[str, Any]) -> dict[str, Any]:
        """Map the typing surface's `Any` inside a JSON result to the codec's dynamic sum.

        This is not a general Any/object erasure: JSON cannot produce an
        arbitrary Python value, so `Any` here means exactly the JSON sum. The
        container shape is kept and only the value positions are narrowed.
        """
        kind = _type_kind(typ)
        if kind == "any":
            return {"kind": "dynval"}
        if not isinstance(typ, dict) and hasattr(typ, "kind"):
            from pyscriptc.tirserde import node_to_dict

            typ = node_to_dict(typ)
        if tget(typ, "optional"):
            return {**typ, "elem": self._json_codec_type(tacc(typ, "elem"))}
        if kind == "list":
            return {**typ, "elem": self._json_codec_type(tacc(typ, "elem"))}
        if kind == "dict":
            return {**typ, "value": self._json_codec_type(tacc(typ, "value"))}
        return typ

    def _json_type(self, node: ast.AST, typ: dict[str, Any], what: str, root: bool = False) -> None:
        kind = _type_kind(typ)
        if kind in {"int", "bool", "str", "float"}:
            return
        if kind == "dynval":
            # Issue #1267: a dynamic annotation is the codec's own sum, so
            # every JSON value fits: the parser assigns the arm instead of
            # checking one (the `PS_JSON_DYN` table entry, `ps_json_loads_dyn`).
            return
        if tget(typ, "optional"):
            self._json_type(node, tacc(typ, "elem"), what)
            return
        if kind == "list":
            if _type_kind(tacc(typ, "elem")) == "bool":
                self.fail(node, "PS2002", "list[bool] is not lowered")
            if root and _type_kind(tacc(typ, "elem")) == "class" and not tget(tacc(typ, "elem"), "optional"):
                # The root list-of-models shape (`response_model=list[X]`,
                # issue #1666's follow-up): the array parses elementwise
                # straight into fresh structs and serializes off the same
                # table. The model gate is the element's own; a class in a
                # deeper container position keeps the fence.
                self._json_model_type(node, tacc(typ, "elem"), what)
                return
            self._json_type(node, tacc(typ, "elem"), what)
            return
        if kind == "dict":
            if _type_kind(tacc(typ, "key")) != "str":
                self.fail(node, "PS2001", "JSON object keys are str")
            if _type_kind(tacc(typ, "value")) == "dynval":
                return
            if _type_kind(tacc(typ, "value")) == "bool":
                self.fail(node, "PS2002", "dict values of bool are not lowered")
            self._json_type(node, tacc(typ, "value"), what)
            return
        if kind == "class" and root:
            # The typed-parse model (issue #1666): the root of a loads call
            # names the parse model, and the root of a dumps call the write
            # one - the gate is the same field-table validation either way.
            # A class nested in a container keeps the fence.
            self._json_model_type(node, typ, what)
            return
        self.fail(node, "PS2001", f"{what} does not lower {_show(typ)}")

    def _json_model_type(self, node: ast.AST, typ: dict[str, Any], what: str) -> None:
        """The typed-parse model gate (issue #1666): a class annotation on
        `json.loads` parses the object directly into the class struct.

        Fields are scalars the table encodes (str, int, float, bool),
        optional scalars, lists of scalars, or nested models; defaults are
        compile-time constants of the numeric kinds or the factory list.
        The class is a plain record — not a tuple, iterator, or exception
        shape. Unions and the deeper compositions are the next slices."""
        self._json_model_gate(node, str(tget(typ, "name") or ""), what, set())

    def _json_union_gate(self, node: ast.AST, name: str, what: str, seen: set[str]) -> None:
        """Validate the discriminator shape of a union model field (issue #1677)."""
        info = self.classes.get(name)
        assert info is not None
        arms = tget(info, "arms") or []
        discrim: str | None = None
        tags: set[Any] = set()
        for arm in arms:
            aname = str(tget(arm, "name") or "")
            ainfo = self.classes.get(aname) or {}
            candidates = []
            for afield in tget(ainfo, "fields", []):
                values = tget(afield, "literal")
                if values and len(values) == 1 and isinstance(values[0], str):
                    candidates.append((str(tget(afield, "name") or ""), values[0]))
            if not candidates:
                self.fail(
                    node,
                    "PS2002",
                    f"{what} union arm {aname} has no single-valued str Literal field to discriminate on (issue #1677)",
                )
            fname, value = candidates[0]
            if discrim is None:
                discrim = fname
            elif discrim != fname:
                self.fail(
                    node,
                    "PS2002",
                    f"{what} union arms disagree on the discriminator field ({discrim} vs {fname}) (issue #1677)",
                )
            if value in tags:
                self.fail(
                    node,
                    "PS2002",
                    f"{what} union arms share the discriminator value {value!r} (issue #1677)",
                )
            tags.add(value)
            self._json_model_gate(node, aname, what, seen, nested=True)

    def _json_model_gate(self, node: ast.AST, name: str, what: str, seen: set[str], nested: bool = False) -> None:
        if name in seen:
            # A model graph with a cycle cannot appear in finite input any
            # deeper than the input itself, but the recursive validation
            # would not terminate; the shapes behind one (forward
            # references) are outside the slice anyway.
            self.fail(node, "PS2002", f"{what} model {name} is recursive, which is not lowered (issue #1666)")
        seen = seen | {name}
        info = self.classes.get(name)
        if info is None:
            self.fail(node, "PS2001", f"{what} does not lower {name}")
        assert info is not None
        if tget(info, "tuple") or tget(info, "iterator") or tget(info, "exception") or tget(info, "synthetic"):
            self.fail(node, "PS2002", f"{what} does not parse the synthetic class {name}")
        if tget(info, "generated_init") != "dataclass":
            # The oracle raises TypeError serializing any instance; the model
            # spelling extends json to dataclasses only (divergence 118), so
            # a plain class keeps the fence rather than silently widening.
            self.fail(node, "PS2001", f"{what} does not lower {name}")
        fields = tget(info, "fields", [])
        if not fields:
            self.fail(node, "PS2002", f"{what} model {name} has no fields to parse into")
        if len(fields) > 255:
            self.fail(node, "PS2002", f"{what} model {name} has more than 255 fields")
        wire_names: dict[str, str] = {}
        for field in fields:
            wire = _json_wire_key(field)
            owner = wire_names.get(wire)
            if owner is not None and owner != str(tacc(field, "name")):
                self.fail(
                    node,
                    "PS2002",
                    f"{what} model {name} keys {owner} and {tacc(field, 'name')}"
                    + f" share the wire name '{wire}' (issue #1838)",
                )
            tset(wire_names, wire, str(tacc(field, "name")))
        for field in fields:
            ftype = tacc(field, "type")
            fkind = _type_kind(ftype)
            if fkind == "class" and tget(ftype, "optional"):
                # The optional arm (issue #1666 slice 2): the cell shape the
                # runtime writes is the opt record the emitter already lays
                # out. The element is the scalar - or the nested model of
                # the optional-composition slice, validated against the same
                # gate with the None default the only one it carries.
                if _type_kind(tacc(ftype, "elem")) == "class":
                    default = tget(field, "default")
                    if tget(field, "factory") is not None or (
                        default is not None and tget(tget(default, "type", {}), "kind") != "none"
                    ):
                        self.fail(
                            node,
                            "PS2002",
                            f"{what} model field {tacc(field, 'name')} is an optional nested model "
                            "with a non-None default (issue #1666)",
                        )
                    self._json_model_gate(node, str(tget(tacc(ftype, "elem"), "name") or ""), what, seen, nested=True)
                    continue
                fkind = _type_kind(tacc(ftype, "elem"))
            elif fkind == "class" and tget(self.classes.get(tget(ftype, "name") or "") or {}, "union"):
                # The discriminated-union field (issue #1677 slice 2): every
                # arm is a model of its own sharing one discriminator field -
                # a same-named field in every arm carrying exactly one Literal
                # value, distinct across arms. The parse scans the object for
                # the key and dispatches on it.
                if tget(field, "default") is not None or tget(field, "factory") is not None:
                    self.fail(
                        node,
                        "PS2002",
                        f"{what} model field {tacc(field, 'name')} is a union with a default (issue #1677)",
                    )
                self._json_union_gate(node, str(tget(ftype, "name") or ""), what, seen)
                continue
            elif fkind == "class":
                # The nested model arm (issue #1666 slice 4): the child is
                # a model of its own, validated against the same gate.
                if tget(field, "default") is not None or tget(field, "factory") is not None:
                    self.fail(
                        node,
                        "PS2002",
                        f"{what} model field {tacc(field, 'name')} is a nested model with a default (issue #1666)",
                    )
                self._json_model_gate(node, str(tget(ftype, "name") or ""), what, seen, nested=True)
                continue
            elif fkind == "list":
                # The list-of-scalar arm (issue #1666 slice 3): the array
                # parses type-directed into the seq. bool elements stay
                # fenced with the rest of the json list[bool] surface.
                ek = _type_kind(tacc(ftype, "elem"))
                if ek == "bool":
                    self.fail(
                        node, "PS2002", f"{what} model field {tacc(field, 'name')} is list[bool], which is not lowered"
                    )
                if ek == "class":
                    # The list-of-model arm: every element recurses into the
                    # child walk. Optional elements and class composition
                    # beyond the plain model stay fenced.
                    if tget(tacc(ftype, "elem"), "optional"):
                        self.fail(
                            node,
                            "PS2002",
                            f"{what} model field {tacc(field, 'name')} is a list of an optional model (issue #1666)",
                        )
                    self._json_model_gate(node, str(tget(tacc(ftype, "elem"), "name") or ""), what, seen, nested=True)
                    fkind = "str"  # pass the scalar gate below
                elif ek not in {"str", "int", "float"}:
                    self.fail(
                        node,
                        "PS2002",
                        f"{what} model field {tacc(field, 'name')} is {_show(ftype)}; "
                        "list elements are flat scalars or models (issue #1666)",
                    )
                else:
                    fkind = "str"  # pass the scalar gate below
            if fkind not in {"str", "int", "float", "bool"}:
                self.fail(
                    node,
                    "PS2002",
                    f"{what} model field {tacc(field, 'name')} is {_show(tacc(field, 'type'))}; "
                    "the typed parse is scalars, optional scalars, scalar lists and nested models (issue #1666)",
                )
            for entry in tget(field, "annotated") or []:
                # The constraint slice of the annotated seam: the forms the
                # generator reads are the pydantic Field kwargs and the bare
                # Ge/Gt/Le/Lt objects over constant arguments. Anything else
                # fences rather than validating too leniently (epic #1659).
                if not isinstance(entry, dict) or tget(entry, "form") != "call":
                    self.fail(
                        node,
                        "PS2002",
                        f"{what} model field {tacc(field, 'name')} carries annotated metadata the constraint "
                        "generator cannot read statically (issue #1666)",
                    )
                short = str(tget(entry, "name") or "").rsplit(".", 1)[-1]
                if short == "Field":
                    known = {"ge", "gt", "le", "lt", "min_length", "max_length", "pattern", "alias"}
                    for key in tget(entry, "kwargs", {}):
                        if key not in known:
                            self.fail(
                                node,
                                "PS2002",
                                f"{what} model field {tacc(field, 'name')} carries the Field constraint {key}, "
                                "which is not lowered; the constraint slice covers ge/gt/le/lt, the "
                                "length bounds and pattern (issue #1666)",
                            )
                    alias = tget(tget(entry, "kwargs", {}), "alias")
                    if alias is not None and not (isinstance(alias, str) and alias):
                        self.fail(
                            node,
                            "PS2002",
                            f"{what} model field {tacc(field, 'name')} carries an alias that is not a non-empty "
                            "str constant (issue #1838)",
                        )
                elif short in {"Ge", "Gt", "Le", "Lt"}:
                    for carg in tget(entry, "args") or []:
                        if isinstance(carg, dict):
                            self.fail(
                                node,
                                "PS2002",
                                f"{what} model field {tacc(field, 'name')} carries a {short} constraint over a name "
                                "reference; the bound is a constant (issue #1666)",
                            )
                elif short == "AfterValidator":
                    # The custom-validator slice (issue #1838): one positional
                    # argument, a bare function name the weave resolves at the
                    # parse site. Dotted references fence for now; chaining is
                    # the later slice. Slice 1 weaves the root model only: a
                    # nested model never gets its own parse statement, so its
                    # validators fence rather than skipping silently.
                    if nested:
                        self.fail(
                            node,
                            "PS2002",
                            f"{what} model field {tacc(field, 'name')} carries an AfterValidator on a nested model; "
                            "the weave covers the root model (issue #1838)",
                        )
                    vargs = tget(entry, "args") or []
                    if len(vargs) != 1 or not isinstance(vargs[0], dict) or not thas(vargs[0], "$ref"):
                        self.fail(
                            node,
                            "PS2002",
                            f"{what} model field {tacc(field, 'name')} carries an AfterValidator whose argument "
                            "is not one bare function name (issue #1838)",
                        )
                    if thas(str(tacc(vargs[0], "$ref")), "."):
                        self.fail(
                            node,
                            "PS2002",
                            f"{what} model field {tacc(field, 'name')} carries an AfterValidator over a dotted "
                            "reference; the validator is a bare module function (issue #1838)",
                        )
                else:
                    self.fail(
                        node,
                        "PS2002",
                        f"{what} model field {tacc(field, 'name')} carries annotated metadata '{tget(entry, 'name')}' "
                        "the constraint generator does not lower (issue #1666)",
                    )
            factory = tget(field, "factory")
            if factory is not None and tget(factory, "name") != "list":
                self.fail(
                    node,
                    "PS2002",
                    f"{what} model field {tacc(field, 'name')} has a {tget(factory, 'name')} factory default; "
                    "only list is lowered (issue #1666)",
                )
            default = tget(field, "default")
            if default is not None:
                if tget(tget(default, "type", {}), "kind") == "none":
                    # The None default of an optional field: the runtime
                    # writes the zeroed cell, no bits needed.
                    continue
                if default is None or isinstance(default, (str, int, bool, list)) or tget(default, "kind") != "const":
                    self.fail(
                        node,
                        "PS2002",
                        f"{what} model field {tacc(field, 'name')} has a non-constant default (issue #1666)",
                    )

    def _json_validator_weave(self, target: str, value: dict[str, Any], stmt: ast.stmt) -> list[dict[str, Any]]:
        """The post-parse validator weave of a typed-parse assignment (issue #1838).

        When the value is the json.loads/load typed parse of a model whose
        fields carry `AfterValidator` entries, the parse is followed by one
        `target.field = fn(target.field)` statement per validated field, in
        field order. The synthesized statements lower through the ordinary
        statement path, so the validator's type checking, the call's own
        lowering and the slot's memory semantics are the language's own.
        """
        if tget(value, "kind") != "call":
            return []
        callee = tget(value, "callee") or {}
        if (
            tget(callee, "kind") != "module"
            or tget(callee, "module") not in {"json", "orjson"}
            or tget(callee, "name") not in {"loads", "load"}
        ):
            return []
        vtype = tget(value, "type") or {}
        if tget(vtype, "kind") != "class":
            return []
        record = self.classes.get(str(tget(vtype, "name") or ""))
        if record is None:
            return []
        pairs: list[tuple[str, str]] = []
        for field in tget(record, "fields", []):
            for entry in tget(field, "annotated") or []:
                if not isinstance(entry, dict) or tget(entry, "form") != "call":
                    continue
                if str(tget(entry, "name") or "").rsplit(".", 1)[-1] != "AfterValidator":
                    continue
                vargs = tget(entry, "args") or []
                if len(vargs) == 1 and isinstance(vargs[0], dict) and thas(vargs[0], "$ref"):
                    pairs.append((str(tacc(field, "name")), str(tacc(vargs[0], "$ref"))))
        out: list[dict[str, Any]] = []
        for fname, fnname in pairs:
            # Built as nodes, not parsed text: the target may be a compiler
            # temp whose name is not a valid Python identifier.
            tree = ast.Assign(
                targets=[
                    ast.Attribute(
                        value=ast.Name(id=target, ctx=ast.Load()),
                        attr=fname,
                        ctx=ast.Store(),
                    )
                ],
                value=ast.Call(
                    func=ast.Name(id=fnname, ctx=ast.Load()),
                    args=[
                        ast.Attribute(
                            value=ast.Name(id=target, ctx=ast.Load()),
                            attr=fname,
                            ctx=ast.Load(),
                        )
                    ],
                    keywords=[],
                ),
            )
            for child in ast.walk(tree):
                child.lineno = getattr(stmt, "lineno", 1)
                child.end_lineno = getattr(stmt, "end_lineno", child.lineno)
                child.col_offset = getattr(stmt, "col_offset", 0)
                child.end_col_offset = getattr(stmt, "end_col_offset", child.col_offset)
            out.extend(self._stmt(tree))
        return out

    def _struct_call(self, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
        if len(node.args) < 1:
            self.fail(node, "PS2003", f"struct.{attr} expects a format")
        fmt = _const_text(node.args[0])
        if fmt is None:
            self.fail(node, "PS2001", "struct format must be a string literal")
        kinds = _struct_arg_kinds(fmt)
        if kinds == "native":
            self.fail(node, "PS2001", "struct native alignment is not lowered")
        if not isinstance(kinds, list):
            self.fail(node, "PS2001", "bad struct format")
        if attr in {"calcsize", "unpack_from"}:
            return self._struct_sized_call(node, span, attr, fmt, kinds)
        format_arg = self._expr(node.args[0])
        if attr == "pack":
            if len(node.args) - 1 != len(kinds):
                self.fail(node, "PS2003", f"struct.pack expects {len(kinds)} value(s) for this format")
            args = [format_arg]
            for kind, arg_node in zip(kinds, node.args[1:], strict=True):
                arg = self._expr(arg_node)
                got = _node_type_kind(arg)
                if kind == "int" and got != "int":
                    self.fail(node, "PS1003", "struct.pack expected an int")
                if kind == "float" and got == "float":
                    pass
                elif kind == "float" and got == "int":
                    pass
                elif kind == "float":
                    self.fail(node, "PS1003", "struct.pack expected a float")
                if kind == "bytes" and got not in {"bytes", "str"}:
                    self.fail(node, "PS1003", "struct.pack expected bytes")
                args.append(arg)
            return _mod_call("struct", "pack", args, _t_leaf("bytes"), span)
        if len(node.args) != 2:
            self.fail(node, "PS2003", "struct.unpack expects 2 argument(s)")
        distinct = set(kinds)
        if len(distinct) > 1:
            self.fail(node, "PS2001", "struct.unpack result types are mixed")
        elem = "int" if not distinct else next(iter(distinct))
        buffer = self._expr(node.args[1])
        if _node_type_kind(buffer) not in {"bytes", "str"}:
            self.fail(node, "PS1003", "struct.unpack buffer is bytes")
        return _mod_call(
            "struct",
            "unpack",
            [format_arg, buffer],
            _t_list(_t_leaf(elem)),
            span,
        )

    def _struct_sized_call(
        self, node: ast.Call, span: dict[str, Any], attr: str, fmt: str, kinds: list[str]
    ) -> dict[str, Any]:
        """`struct.calcsize` (a constant) and `struct.unpack_from` over a literal format.

        Both need the byte size at lower time, so the format must open with an
        explicit `<`, `>`, `!` or `=` (the native `@` default aligns and is fenced).
        """

        if not fmt.lstrip(" \t\n\r").startswith(("<", ">", "!", "=")):
            self.fail(node, "PS2001", "struct native alignment is not lowered")
        try:
            size = struct.calcsize(fmt)
        except struct.error:
            self.fail(node, "PS2001", "bad struct format")
        if attr == "calcsize":
            if len(node.args) != 1:
                self.fail(node, "PS2003", "struct.calcsize expects 1 argument(s)")
            return self._expr(ast.copy_location(ast.Constant(value=size), node))
        if len(node.args) not in {2, 3}:
            self.fail(node, "PS2003", "struct.unpack_from expects 2 or 3 argument(s)")
        distinct = set(kinds)
        if len(distinct) > 1:
            self.fail(node, "PS2001", "struct.unpack result types are mixed")
        elem = "int" if not distinct else next(iter(distinct))
        buffer = self._expr(node.args[1])
        if _node_type_kind(buffer) not in {"bytes", "str"}:
            self.fail(node, "PS1003", "struct.unpack_from buffer is bytes")
        if len(node.args) == 3:
            offset = self._expr(node.args[2])
            if _node_type_kind(offset) != "int":
                self.fail(node, "PS1003", "struct.unpack_from offset is an int")
        else:
            offset = self._expr(ast.copy_location(ast.Constant(value=0), node))
        sized = self._expr(ast.copy_location(ast.Constant(value=size), node))
        return _mod_call(
            "struct",
            "unpack_from",
            [self._expr(node.args[0]), buffer, offset, sized],
            _t_list(_t_leaf(elem)),
            span,
        )


def _json_wire_key(field: dict[str, Any]) -> str:
    """The wire key one model field parses and writes (issue #1838): the
    `Field(alias=)` spelling renames the key both directions; without it
    the key is the field name."""

    for entry in tget(field, "annotated") or []:
        if not isinstance(entry, dict) or tget(entry, "form") != "call":
            continue
        if str(tget(entry, "name") or "").rsplit(".", 1)[-1] != "Field":
            continue
        alias = tget(tget(entry, "kwargs", {}), "alias")
        if isinstance(alias, str) and alias:
            return alias
    return str(tacc(field, "name"))


def _type_name(typ: dict[str, Any]) -> str:
    """The class name of a class-typed type record."""

    name: str = tacc(typ, "name")
    return name


def _t_leaf(kind: str) -> dict[str, Any]:
    """The leaf type dict one type record spells."""

    return _ir.t_leaf(kind)


def _t_list(elem: dict[str, Any], set_: bool = False) -> dict[str, Any]:
    """The list type dict one type record spells."""

    return _ir.t_list(dict_to_type(elem), set_)


def _t_class(name: str) -> dict[str, Any]:
    """The class type dict one type record spells."""

    return _ir.t_class(name)


def _const_float_text(text: str, span: dict[str, Any]) -> dict[str, Any]:
    """The float constant node from its decimal text."""
    return _ir.const_node(_ir.P_STR, text, _mk_type(_t_leaf("float")), _mk_span(span))


def _const_text(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _capturing_groups(pattern: str) -> int:
    index = 0
    groups = 0
    size = len(pattern)
    while index < size:
        char = pattern[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            index += 1
            if index < size and pattern[index] == "^":
                index += 1
            if index < size and pattern[index] == "]":
                index += 1
            while index < size and pattern[index] != "]":
                if pattern[index] == "\\" and index + 1 < size:
                    index += 2
                    continue
                index += 1
            if index < size:
                index += 1
            continue
        if char == "(":
            if index + 2 < size and pattern[index + 1] == "?" and pattern[index + 2] == ":":
                index += 3
                continue
            if index + 1 < size and pattern[index + 1] == "?":
                index += 1
                continue
            groups += 1
        index += 1
    return groups


def _struct_arg_kinds(fmt: str) -> list[str] | str:
    """Argument kinds for a struct format, or `native` / `bad`."""

    index = 0
    kinds: list[str] = []
    size = len(fmt)
    while index < size:
        char = fmt[index]
        if char in " \t\n\r<>!=":
            index += 1
            continue
        if char == "@":
            return "native"
        count = 1
        if char.isdigit():
            count = 0
            while index < size and fmt[index].isdigit():
                count = count * 10 + (ord(fmt[index]) - 48)
                index += 1
            if index >= size:
                return "bad"
            char = fmt[index]
        index += 1
        if char == "s":
            kinds.append("bytes")
            continue
        if char == "x":
            continue
        if char in "bBhHiIlLqQ":
            kinds.extend(["int"] * count)
            continue
        if char in "fd":
            kinds.extend(["float"] * count)
            continue
        return "bad"
    return kinds


_ASCII_SPACE = " \t\n\r\v\f"
_FLOAT_WORDS = {"inf": "inf", "infinity": "inf", "nan": "nan"}
