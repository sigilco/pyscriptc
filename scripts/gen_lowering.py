#!/usr/bin/env python3
"""The lowering-rows generator and validator (issue #2232).

The stdlib surface's table-shaped majority is declared as data rows in
`lowering/<module>.toml`; this script is the only consumer contract of
the schema. Increment 1 is the validation gates (spec section 7): every
row is checked against the wiring, the runtime symbols, the member
clauses, and the support probes it implies, so a row that drifts from
reality fails CI with a named cause. Generation emits the handler modules
of migrated rows; the validator still reads the handwritten seams of the
modules waiting for their migration slice. Dotted logical module names keep
their dots in typed IR and diagnostics; only the generated Python artifact
and dispatcher names are sanitized.

Usage: `uv run python scripts/gen_lowering.py validate` (exit 1 names
every failure).
"""

from __future__ import annotations

import json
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


def _feature_registry() -> set[str]:
    """The closed feature-name registry of lowering/features.toml. An empty
    registry is a valid state: every requires/conflicts reference is then
    unknown, which is exactly the drift the gate exists to catch."""
    path = LOWERING / "features.toml"
    if not path.exists():
        return set()
    rows = tomllib.loads(path.read_text())
    return {str(name) for name in rows.get("feature", {})}


_MEMBER_KEYS = {
    "name",
    "emit",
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
    "probe",
    "case",
    "diagnostic",
    "lane",
    "bindable",
    "prebaked",
    "int_identity",
    "intrinsic",
    "algorithm",
    "update_symbol",
}
_CASE_KEYS = {"on", "symbol", "returns", "identity", "fence"}
_PARAM_KEYS = {"name", "type", "const", "default", "required"}
_FENCE_KEYS = {"code", "when", "message"}
_KINDS = {"function", "unsupported"}
_CLASSES = {"pure", "templated", "escape", "fill", "optional-match", "optional-hit", "scalar-pair", "hash-constructor"}
_TYPES = {"int", "str", "bytes", "float", "bool", "list[str]", "dict[str,str]", "dict[str,list[str]]"}
_PARAM_TYPES = _TYPES | {"buf"}
_CLASS_TYPE = re.compile(r"^class:[A-Za-z_]\w*$")
_OPTIONAL_CLASS_TYPE = re.compile(r"^optional:class:[A-Za-z_]\w*$")
_OPTIONAL_HIT_TYPE = re.compile(r"^optional:(int|str|bytes|float|bool)$")
_PAIR_TYPE = re.compile(r"^tuple\[float,(float|int)\]$")

# The compile-positive spelling of the object rows the grammar knows how
# to build. These stay probe expressions rather than harness variables
# because the harness's typed parameter list is scalar-only.
_CLASS_PROBE_ARG = {
    ("time", "StructTime"): "time.localtime()",
    ("datetime", "Date"): "datetime.date(n, n, n)",
    ("datetime", "Time"): "datetime.time(n, n, n)",
}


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
    runtime_units = module["runtime"]
    if isinstance(runtime_units, str):
        runtime_units = [runtime_units]
    # A module's symbols can span compilation units (os lives in ps_path,
    # ps_osfd and ps_sub); the symbol gate reads them as one text.
    runtime_text = ""
    for unit in runtime_units:
        runtime_source = RUNTIME / str(unit)
        if not runtime_source.exists() and str(unit).endswith(".c"):
            # The zig runtime ports replace a C unit with its same-named
            # zig twin; a row naming the C spelling still means that unit.
            zig_twin = runtime_source.with_suffix(".zig")
            if zig_twin.exists():
                runtime_source = zig_twin
        if runtime_source.exists():
            runtime_text += runtime_source.read_text()
        else:
            _fail(errors, where, f"the runtime compilation unit {unit} does not exist")
    restlower_text = RESTLOWER_INIT.read_text()
    stdmore_text = STDMORE.read_text()
    calls_more_text = (ROOT / "src" / "pyscriptc" / "lower" / "_calls_more.py").read_text()
    stdlib_text = (ROOT / "src" / "pyscriptc" / "lower" / "_stdlib.py").read_text()
    stdlib_bind_text = (ROOT / "src" / "pyscriptc" / "lower" / "_stdlib_bind.py").read_text()
    expr_text = (ROOT / "src" / "pyscriptc" / "lower" / "_expr.py").read_text()
    builtins_text = (ROOT / "src" / "pyscriptc" / "restlower" / "_builtins.py").read_text()
    emit_stdlib_text = (ROOT / "src" / "pyscriptc" / "emit" / "llvm" / "_stdlib.py").read_text()
    runtime_text_llvm = (ROOT / "src" / "pyscriptc" / "emit" / "llvm" / "_runtime.py").read_text()
    support_text = SUPPORT_DATA.read_text() if SUPPORT_DATA.exists() else ""

    registry = _feature_registry()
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
            _label, snippet, code = generate_probe_no_unsupported(name, member)
            if snippet not in support_text:
                _fail(
                    errors,
                    at,
                    f"the generated negative probe is not in support_data.toml: {snippet!r} expecting {code}"
                    " (the probe-drift gate)",
                )
            continue

        # A function row.
        mclass = member.get("class")
        if mclass not in _CLASSES:
            _fail(errors, at, f"class {mclass!r} is not one of {sorted(_CLASSES)}")
        diagnostic = member.get("diagnostic")
        if diagnostic is not None and diagnostic != "fixed":
            _fail(errors, at, f"diagnostic {diagnostic!r} is not fixed")
        lane = member.get("lane", "abi")
        if lane not in {"abi", "module"}:
            _fail(errors, at, f"lane {lane!r} is not abi or module")
        for flag in ("bindable", "prebaked", "int_identity", "intrinsic"):
            if flag in member and not isinstance(member[flag], bool):
                _fail(errors, at, f"{flag} is a bool")
        if mclass == "escape":
            # The escape class is the documented-and-socially-acceptable
            # handwritten member: the row records the negative space of the
            # grammar (copy.deepcopy's recursive copyable predicate), not a
            # compilable shape, so the function-row gates do not apply.
            continue
        if mclass == "templated":
            _validate_templated(errors, at, name, member, runtime_text, support_text)
            continue
        symbol = member.get("symbol")
        if mclass in {"optional-match", "optional-hit", "scalar-pair"}:
            if not symbol:
                _fail(errors, at, "no runtime symbol prefix")
            elif runtime_text:
                if mclass == "optional-match":
                    suffixes = ("hit", "make")
                elif mclass == "optional-hit":
                    suffixes = ("hit", "get")
                else:
                    suffixes = ("first", "second")
                missing_symbols = [
                    candidate
                    for candidate in (f"{symbol}_{suffixes[0]}", f"{symbol}_{suffixes[1]}")
                    if not re.search(rf"\b{re.escape(candidate)}\b", runtime_text)
                ]
                if missing_symbols:
                    _fail(
                        errors,
                        at,
                        f"symbols {missing_symbols} are not in {module['runtime']} (the never-emitted-symbol gate)",
                    )
        elif member.get("intrinsic"):
            if symbol:
                _fail(errors, at, "an intrinsic row carries no runtime symbol")
            if f'if name == "{mname}"' not in emit_stdlib_text:
                _fail(errors, at, "an intrinsic row needs its inline emitter case")
        elif not symbol:
            _fail(errors, at, "no runtime symbol")
        elif runtime_text and not re.search(rf"\b{re.escape(str(symbol))}\b", runtime_text):
            _fail(errors, at, f"symbol {symbol} is not in {module['runtime']} (the never-emitted-symbol gate)")
        if not member.get("returns"):
            _fail(errors, at, "no return kind")
        returns = str(member.get("returns", ""))
        if mclass == "optional-match":
            if not _OPTIONAL_CLASS_TYPE.match(returns):
                _fail(errors, at, "an optional-match row returns optional:class:<Name>")
            if not member.get("probe"):
                _fail(errors, at, "an optional-match row spells its compile-positive probe explicitly (the probe key)")
        elif mclass == "optional-hit":
            if not _OPTIONAL_HIT_TYPE.match(returns):
                _fail(errors, at, "an optional-hit row returns optional:<scalar>")
            if not member.get("probe"):
                _fail(errors, at, "an optional-hit row spells its compile-positive probe explicitly (the probe key)")
        elif mclass == "scalar-pair":
            if not _PAIR_TYPE.match(returns):
                _fail(errors, at, "a scalar-pair row returns tuple[float,float] or tuple[float,int]")
            if not member.get("probe"):
                _fail(errors, at, "a scalar-pair row spells its compile-positive probe explicitly (the probe key)")
        elif mclass == "hash-constructor":
            if not _CLASS_TYPE.match(returns):
                _fail(errors, at, "a hash-constructor row returns class:<Name>")
            if not member.get("probe"):
                _fail(errors, at, "a hash-constructor row spells its compile-positive probe explicitly (the probe key)")
            algorithm = member.get("algorithm")
            if not isinstance(algorithm, int) or isinstance(algorithm, bool):
                _fail(errors, at, "a hash-constructor row carries its integer algorithm id")
            update_symbol = member.get("update_symbol")
            if not update_symbol:
                _fail(errors, at, "a hash-constructor row carries update_symbol")
            elif runtime_text and not re.search(rf"\b{re.escape(str(update_symbol))}\b", runtime_text):
                _fail(
                    errors, at, f"symbol {update_symbol} is not in {module['runtime']} (the never-emitted-symbol gate)"
                )
        elif _CLASS_TYPE.match(returns):
            probe = member.get("probe")
            if not probe:
                _fail(errors, at, "a class-returning row spells its compile-positive probe explicitly (the probe key)")
        elif returns == "buf":
            _fail(errors, at, "buf is a parameter-only row type")
        elif returns not in _TYPES and returns != "none":
            _fail(errors, at, f"returns {returns!r} is not one of {sorted(_TYPES)}, none, or class:<Name>")

        params = member.get("params", [])
        if not isinstance(params, list):
            _fail(errors, at, "params is not a list")
            params = []
        class_probe_missing = False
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
            if not arms or any(
                not (arm in _PARAM_TYPES or (isinstance(arm, str) and _CLASS_TYPE.match(arm))) for arm in arms
            ):
                _fail(
                    errors,
                    pat,
                    f"type {ptype!r} is not one of {sorted(_PARAM_TYPES)} or class:<Name> (or a list of them)",
                )
            class_arms = [arm for arm in arms if isinstance(arm, str) and _CLASS_TYPE.match(arm)]
            if class_arms:
                if len(arms) != 1:
                    _fail(errors, pat, "a class-typed param cannot join a union yet")
                elif (name, class_arms[0].removeprefix("class:")) not in _CLASS_PROBE_ARG:
                    class_probe_missing = True
                    _fail(errors, pat, f"class param {class_arms[0]!r} has no probe construction spelling")
            if param.get("required") and param.get("default") is not None:
                _fail(errors, pat, "required and default exclude each other")
            default = param.get("default")
            if default is not None and not param.get("const"):
                # A non-const default is the value inlined when the caller
                # omits the argument, so the literal carries the param's
                # own type: a bool default spells true/false, an int an
                # integer, a str a string. (The const shape keeps its
                # historical str spelling, read as the int digits.)
                lit_types = {"bool": bool, "int": int, "str": str, "float": float}
                want = lit_types.get(str(arms[0])) if len(arms) == 1 else None
                if want is None or not isinstance(default, want) or (want is int and isinstance(default, bool)):
                    _fail(errors, pat, f"the default literal must carry the param type {arms[0]!r}")
                if len(arms) > 1:
                    _fail(errors, pat, "a multi-arm param cannot carry a value default yet")

        if mclass in {"fill", "optional-match"}:
            row_params = [param for param in params if isinstance(param, dict)]
            if not _fill_tail_is_contiguous(row_params):
                if _first_default_index(row_params) is None:
                    _fail(errors, at, f"a {mclass} row declares the optional tail it preserves")
                else:
                    _fail(errors, at, f"a {mclass} row's defaults form one contiguous tail")
            if any(param.get("const") or param.get("required") for param in row_params):
                _fail(errors, at, f"a {mclass} row uses ordinary named params, not const or required slots")

        if mclass == "hash-constructor":
            row_params = [param for param in params if isinstance(param, dict)]
            if len(row_params) != 1 or row_params[0].get("type") != "buf":
                _fail(errors, at, "a hash-constructor row takes exactly one buf parameter")
            if any(
                param.get("const") or param.get("required") or param.get("default") is not None for param in row_params
            ):
                _fail(errors, at, "a hash-constructor row uses one ordinary positional parameter")

        if mclass in {"optional-hit", "scalar-pair"}:
            row_params = [param for param in params if isinstance(param, dict)]
            want = "str" if mclass == "optional-hit" else "float"
            if len(row_params) != 1 or row_params[0].get("type") != want:
                _fail(errors, at, f"a {mclass} row takes exactly one {want} parameter")
            if any(
                param.get("const") or param.get("required") or param.get("default") is not None for param in row_params
            ):
                _fail(errors, at, f"a {mclass} row uses one ordinary positional parameter")

        if member.get("int_identity"):
            first = params[0] if len(params) == 1 and isinstance(params[0], dict) else {}
            if len(params) != 1 or first.get("type") != "float" or str(member.get("returns")) != "int":
                _fail(errors, at, "int_identity is exactly one float parameter returning int")
            if member.get("intrinsic"):
                _fail(errors, at, "int_identity and intrinsic exclude each other")

        for relation in ("requires", "conflicts"):
            entries = member.get(relation)
            if entries is None:
                continue
            if not isinstance(entries, list) or any(not isinstance(e, str) for e in entries):
                _fail(errors, at, f"{relation} is a list of feature names")
                continue
            unknown = [e for e in entries if e not in registry]
            if unknown:
                _fail(
                    errors,
                    at,
                    (
                        f"{relation} names unregistered features {sorted(unknown)}"
                        " - lowering/features.toml is the closed registry"
                    ),
                )

        # The wiring gates: the row must be reachable end to end. These
        # read the handwritten wiring as text; when generation lands the
        # same assertions hold of the generated sections.
        # Wiring is either a dispatch row in the restlower registry (the
        # generated-handler path) or a fixed-sig entry the `_fixed_call`
        # lane consumes - both end at the same ABI call, and the migration
        # wave moves a module from the second shape to the first.
        fixed_wired = (
            re.search(rf'"{re.escape(str(mname))}":\s*sig\(', stdmore_text) is not None and f'"{name}"' in stdmore_text
        )
        # math is the first queued-module family migration: its generated
        # dispatcher enters through lower/_calls_more.py rather than the
        # restlower registry, and its registry constants carry the binding,
        # value-diagnostic and emitter seams. Require the whole seam, not just
        # the dispatch import.
        math_direct_wired = name == "math" and all(
            marker in text
            for marker, text in (
                ("_math_row_call", calls_more_text),
                ("MATH_ROW_RETURNS", stdlib_bind_text),
                ("MATH_ROW_BINDABLE", stdlib_bind_text),
                ("MATH_ROW_BINDABLE", expr_text),
                ("MATH_ROW_BINDABLE", builtins_text),
                ("MATH_ROW_SYMBOLS", emit_stdlib_text),
                ("MATH_ROW_SYMBOLS", runtime_text_llvm),
            )
        )
        # re is the second direct seam: re stays in the lowerer's queued-module
        # dispatch because the optional-match and group-tuple rows are
        # handwritten there. The generated rows answer through the same seam.
        re_direct_wired = name == "re" and "_re_row_call" in stdlib_text
        direct_wired = math_direct_wired or re_direct_wired
        if f'("{name}", "{mname}")' not in restlower_text and not fixed_wired and not direct_wired:
            _fail(
                errors,
                at,
                "no dispatch row in restlower/__init__.py, fixed-sig entry in stdmore.py, "
                "or direct queued-module wiring (the forgotten-wiring gate)",
            )
        if not direct_wired and (f'"{mname}"' not in stdmore_text or f'"{name}"' not in stdmore_text):
            _fail(errors, at, "no member_callable clause in stdmore.py")
        probe_hit = re.search(rf"{re.escape(str(mname))}\(", support_text)
        if not probe_hit:
            _fail(errors, at, "no compile-positive probe in support_data.toml")
        elif not class_probe_missing:
            missing_probe = next(
                (probe for probe in generate_probe_ok(name, member) if probe not in support_text), None
            )
            if missing_probe is not None:
                _fail(
                    errors,
                    at,
                    f"the generated compile-positive probe is not in support_data.toml: {missing_probe!r}"
                    " (the probe-drift gate)",
                )


_CASE_KINDS = {"int", "float", "str", "bytes", "bool", "list", "dict", "set"}

# The probe-harness spelling of each dispatch kind: the typed variable the
# harness carries and the annotation the compile-positive probe assigns.
# Harness params: s:str b:bytes n:int x:float t:bool xs:list[int]
# ss:list[str] d:dict[str,int] ds:dict[str,str] dls:dict[str,list[str]]
# st:set[int] p:P.
_KIND_PROBE = {
    "int": ("n", "int"),
    "float": ("x", "float"),
    "str": ("s", "str"),
    "bytes": ("b", "bytes"),
    "bool": ("t", "bool"),
    "list": ("xs", "list[int]"),
    "dict": ("d", "dict[str, int]"),
    "set": ("st", "set[int]"),
}


def _validate_templated(
    errors: list[str], at: str, modname: str, member: dict, runtime_text: str, support_text: str
) -> None:
    """The templated row class: type-case dispatch over the first positional
    argument. Demonstrated by copy.copy/ps_copy_seq+map, builtins.abs
    ps_abs_i64/f64 and round's identity case (the spec's 3+ repetition
    rule); the grammar covers the intersection - a single dispatch
    argument, per-kind cases carrying a symbol or the identity, and one
    row-level fence for the kinds no case covers. copy.deepcopy's
    recursive copyable predicate and bisect's two-argument coupling stay
    escape-class."""
    mname = str(member.get("name", "?"))
    cases = member.get("case")
    if not isinstance(cases, list) or not cases:
        _fail(errors, at, "a templated row declares [[member.case]] tables")
        return
    fence = member.get("fence")
    if not isinstance(fence, dict) or not fence.get("code") or not fence.get("message"):
        _fail(errors, at, "a templated row declares its uncovered-kind fence code and message")
    covered: set[str] = set()
    for cindex, case in enumerate(cases):
        cat = f"{at} case[{cindex}]"
        if not isinstance(case, dict):
            _fail(errors, cat, "case is not a table")
            continue
        unknown = set(case) - _CASE_KEYS
        if unknown:
            _fail(errors, cat, f"unknown keys {sorted(unknown)}")
        on = case.get("on")
        arms = on if isinstance(on, list) else [on]
        if not arms or any(arm not in _CASE_KINDS for arm in arms):
            _fail(errors, cat, f"on {on!r} is not one of {sorted(_CASE_KINDS)} (or a list of them)")
            continue
        for arm in arms:
            if arm in covered:
                _fail(errors, cat, f"kind {arm} is covered by an earlier case")
            covered.add(str(arm))
        shapes = sum(1 for key in ("symbol", "identity") if case.get(key))
        if shapes != 1:
            _fail(errors, cat, "a case carries exactly one of symbol or identity = true")
            continue
        if case.get("symbol"):
            symbol = str(case["symbol"])
            if runtime_text and not re.search(rf"\b{re.escape(symbol)}\b", runtime_text):
                _fail(errors, cat, f"symbol {symbol} is not in the module runtime (the never-emitted-symbol gate)")
        if "returns" in case and case["returns"] not in _TYPES and case["returns"] != "self":
            _fail(errors, cat, f"returns {case['returns']!r} is one of {sorted(_TYPES)} or self (the input's own type)")
    # The wiring gates, templated spelling: the row routes per-attribute,
    # the generated handler's module twin keeps any escape members.
    if f'("{modname}", "{mname}")' not in RESTLOWER_INIT.read_text():
        _fail(errors, at, "no per-attribute dispatch row in restlower/__init__.py (the forgotten-wiring gate)")
    if f'"{mname}"' not in STDMORE.read_text() or f'"{modname}"' not in STDMORE.read_text():
        _fail(errors, at, "no member_callable clause in stdmore.py")
    for probe in generate_probe_ok_templated(modname, member):
        if probe not in support_text:
            _fail(
                errors,
                at,
                f"the generated compile-positive probe is not in support_data.toml: {probe!r} (the probe-drift gate)",
            )


def _emit_kind_dispatch(modname: str, member: dict) -> str:
    """The templated body: reject keywords, one positional argument, then
    the kind split - each case emits its ABI call or returns the argument,
    and the kinds no case covers fence with the row's declared negative."""
    mname = str(member["name"])
    fence = member.get("fence") or {}
    fcode = str(fence.get("code", "PS1003"))
    fmsg = str(fence.get("message", f"{modname}.{mname} is not lowered for this type"))
    lines = [f"def {_member_fn(mname)}(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:"]
    lines.append("    lo._reject_keywords(node)")
    lines.append("    if len(node.args) != 1:")
    lines.append(f'        lo.fail(node, "PS2003", "{modname}.{mname} expects 1 argument(s)")')
    lines.append("    arg0 = lo._expr(node.args[0])")
    lines.append('    kind = tacc(tacc(arg0, "type"), "kind")')
    cases = list(member.get("case", []))
    first = True
    for case in cases:
        on = case["on"]
        arms = on if isinstance(on, list) else [on]
        cond = " or ".join(f'kind == "{arm}"' for arm in arms)
        keyword = "if" if first else "elif"
        first = False
        lines.append(f"    {keyword} {cond}:")
        if case.get("identity"):
            lines.append("        return arg0")
        else:
            returns = str(case.get("returns", "self"))
            if returns == "self":
                type_expr = 'tacc(arg0, "type")'
            else:
                type_expr = f'{{"kind": "{returns}"}}'
            lines.append(
                f'        return lo._abi_call("{modname}", "{mname}", [arg0], {type_expr}, "{case["symbol"]}", span)'
            )
    lines.append(
        f'    lo.fail(node, "{fcode}", f"{fmsg} {{kind}}")'
        if "{kind}" not in fmsg
        else f'    lo.fail(node, "{fcode}", f"{fmsg}")'
    )
    lines.append('    raise AssertionError("unreachable")')
    return "\n".join(lines)


def generate_probe_ok_templated(modname: str, member: dict) -> list[str]:
    """One compile-positive probe per case arm: the harness variable of the
    case's kind, assigned to the arm's own annotation. The identity cases
    probe the pass-through; the symbol cases probe the ABI spelling."""
    out: list[str] = []
    for case in member.get("case", []):
        on = case["on"]
        arms = on if isinstance(on, list) else [on]
        for arm in arms:
            var, annotation = _KIND_PROBE[str(arm)]
            out.append(f"y: {annotation} = {modname}.{member['name']}({var})")
    return out


def generate_probe_no_templated(modname: str, member: dict) -> tuple[str, str, str] | None:
    """The type-negative probe of a templated row: the first probe-able kind
    no case covers fences with the row's declared code."""
    covered = set()
    for case in member.get("case", []):
        on = case["on"]
        covered.update(str(arm) for arm in (on if isinstance(on, list) else [on]))
    wrong = next(
        (kind for kind in ("str", "bytes", "int", "float", "bool", "list", "dict", "set") if kind not in covered), None
    )
    if wrong is None:
        return None
    var, _annotation = _KIND_PROBE[wrong]
    label = f"{modname}.{member['name']} of an unlowered type"
    snippet = f"y = {modname}.{member['name']}({var})"
    code = str((member.get("fence") or {}).get("code", "PS1003"))
    return (label, snippet, code)


def _container_parts(kind: str, outer: str) -> list[str]:
    """The comma-separated parts inside one simple container spelling."""
    inner = kind[len(outer) + 1 : -1]
    parts = []
    start = 0
    depth = 0
    for index, char in enumerate(inner):
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(inner[start:index])
            start = index + 1
    parts.append(inner[start:])
    return parts


def _type_expr(kind: str) -> str:
    """The IR type literal of one row type."""
    if kind.startswith("tuple[") and kind.endswith("]"):
        first, second = _container_parts(kind, "tuple")
        name = f"tuple_2_{first}_{second}"
        label = f"tuple[{first}, {second}]"
        return '{"kind": "class", "name": "' + name + '", "label": "' + label + '"}'
    if kind.startswith("list[") and kind.endswith("]"):
        return '{"kind": "list", "elem": ' + _type_expr(_container_parts(kind, "list")[0]) + "}"
    if kind.startswith("dict[") and kind.endswith("]"):
        key, value = _container_parts(kind, "dict")
        return '{"kind": "dict", "key": ' + _type_expr(key) + ', "value": ' + _type_expr(value) + "}"
    if _CLASS_TYPE.match(kind):
        return '{"kind": "class", "name": "' + kind.removeprefix("class:") + '"}'
    return f'{{"kind": "{kind}"}}'


def _abi_line(
    modname: str, mname: str, args_text: str, returns: str, symbol: str, args_is_list: bool = False
) -> list[str]:
    """The return line of a member body, wrapped the way ruff format
    splits a call that outgrows the 120-column line: args on one indented
    line first, one per line with the magic trailing comma past that."""
    type_expr = _type_expr(returns)
    args_expr = args_text if args_is_list else f"[{args_text}]"
    one = f'    return lo._abi_call("{modname}", "{mname}", {args_expr}, {type_expr}, "{symbol}", span)'
    if len(one) <= 120:
        return [one]
    inner = f'        "{modname}", "{mname}", {args_expr}, {type_expr}, "{symbol}", span'
    if len(inner) <= 120:
        return ["    return lo._abi_call(", inner, "    )"]
    return [
        "    return lo._abi_call(",
        f'        "{modname}",',
        f'        "{mname}",',
        f"        {args_expr},",
        f"        {type_expr},",
        f'        "{symbol}",',
        "        span,",
        "    )",
    ]


def _type_label(arm: str) -> str:
    """The human spelling of one row type in a generated diagnostic."""
    if arm == "buf":
        return "str or bytes"
    if arm.startswith("list[") and arm.endswith("]"):
        return "list[" + _type_label(_container_parts(arm, "list")[0]) + "]"
    if arm.startswith("dict[") and arm.endswith("]"):
        key, value = _container_parts(arm, "dict")
        return "dict[" + _type_label(key) + ", " + _type_label(value) + "]"
    if _CLASS_TYPE.match(arm):
        return arm.removeprefix("class:")
    return arm


def _emit_type_check(
    lines: list[str],
    var: str,
    arms: list[str],
    modname: str,
    mname: str,
    fixed: bool = False,
    int_identity: bool = False,
) -> None:
    """Emit the kind constraint of one parameter. The legacy template keeps
    its generic message byte-for-byte; diagnostic = "fixed" is the exact
    fixed-lane message a migration must preserve under the frozen TIR corpus."""
    if len(arms) == 1 and arms[0] == "float":
        lines.append(f'    if tacc(tacc({var}, "type"), "kind") == "int":')
        if int_identity:
            lines.append(f"        return {var}")
        else:
            lines.append(f"        {var} = _cast_float({var}, span)")
        lines.append(f'    if tacc(tacc({var}, "type"), "kind") != "float":')
    elif len(arms) == 1 and arms[0] == "list[str]":
        lines.append(
            f'    if tacc(tacc({var}, "type"), "kind") != "list" or '
            f'tacc(tacc(tacc({var}, "type"), "elem"), "kind") != "str":'
        )
    elif len(arms) == 1 and arms[0] == "buf":
        lines.append(f'    if tacc(tacc({var}, "type"), "kind") not in {{"str", "bytes"}}:')
    elif len(arms) == 1 and str(arms[0]).startswith("dict["):
        lines.append(f'    if not types_equal(tacc({var}, "type"), {_type_expr(arms[0])}):')
    elif len(arms) == 1 and _CLASS_TYPE.match(arms[0]):
        lines.append(f'    if not types_equal(tacc({var}, "type"), {_type_expr(arms[0])}):')
    elif len(arms) == 1:
        lines.append(f'    if tacc(tacc({var}, "type"), "kind") != "{arms[0]}":')
    else:
        joined = ", ".join(f'"{arm}"' for arm in arms)
        lines.append(f'    if tacc(tacc({var}, "type"), "kind") not in {{{joined}}}:')
    if fixed:
        labels = [_type_label(str(arm)) for arm in arms]
        expected = labels[0] if len(labels) == 1 else " or ".join(labels)
        message = f"{modname}.{mname} argument is " + "{_show(tacc(" + var + ", 'type'))}, expected " + expected
        one = '        lo.fail(node, "PS1003", f"' + message + '")'
        if len(one) <= 120:
            lines.append(one)
        else:
            lines.append("        lo.fail(")
            lines.append('            node, "PS1003", f"' + message + '"')
            lines.append("        )")
    else:
        lines.append(f'        lo.fail(node, "PS1003", "{modname}.{mname} argument is {_type_label(str(arms[0]))}")')


def _module_key(modname: str) -> str:
    """The Python module identifier of a logical module row file.

    Dotted module names (`urllib.parse`) cannot spell the generated module
    or dispatcher directly; the logical name still carries the dots into the
    typed IR and diagnostics.
    """
    return re.sub(r"\W", "_", modname)


def _member_fn(mname: str) -> str:
    """The Python function identifier of one row name."""
    return "_lower_" + re.sub(r"\W", "_", mname)


def _first_default_index(params: list) -> int | None:
    """The first row slot carrying a default, or None."""
    return next((index for index, param in enumerate(params) if param.get("default") is not None), None)


def _fill_tail_is_contiguous(params: list) -> bool:
    """Every slot from the first default onward carries a default."""
    first_default = _first_default_index(params)
    return first_default is not None and all(param.get("default") is not None for param in params[first_default:])


def _fill_param_lines(param: dict) -> list[str]:
    """The generated literal for one `_fill_args` parameter record."""
    pname = json.dumps(str(param["name"]))
    type_expr = _type_expr(str(param["type"]))
    default = param.get("default")
    if default is None:
        return [f'        {{"name": {pname}, "type": {type_expr}}},']
    value = json.dumps(str(default))
    const = f'{{"kind": "const", "value": {value}, "type": {type_expr}, "span": span}}'
    return [
        "        {",
        f'            "name": {pname},',
        f'            "type": {type_expr},',
        f'            "default": {const},',
        "        },",
    ]


def _emit_fill_wave(modname: str, member: dict) -> str:
    """The wave lane's named-signature shape.

    `_fill_args` owns keyword placement, splats, default insertion, type
    checks and caller-order pinning. The row supplies the same param records
    the fixed lane built in place, so migrating a wave member preserves its
    typed IR instead of flattening keyword evaluation into parameter order.
    """
    mname = str(member["name"])
    params = list(member.get("params", []))
    lines = [f"def {_member_fn(mname)}(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:"]
    lines.append("    params = [")
    for param in params:
        lines.extend(_fill_param_lines(param))
    lines.append("    ]")
    lines.append(f'    args = lo._fill_args(node, params, "{modname}.{mname}")')
    returns = str(member["returns"])
    symbol = str(member.get("symbol", ""))
    emit_symbol = "" if member.get("lane") == "module" else symbol
    lines.extend(_abi_line(modname, mname, "args", returns, emit_symbol, args_is_list=True))
    return "\n".join(lines)


def _emit_optional_match(modname: str, member: dict) -> str:
    """The repeated hit-then-fill optional match shape.

    The two runtime runs share the already-filled argument nodes exactly the
    way the handwritten lane did: `_fill_args` owns placement and keyword
    evaluation, then the probe decides whether the make call fills the cell.
    """
    mname = str(member["name"])
    params = list(member.get("params", []))
    elem = str(member["returns"]).removeprefix("optional:class:")
    symbol = str(member["symbol"])
    lines = [f"def {_member_fn(mname)}(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:"]
    lines.append("    params = [")
    for param in params:
        lines.extend(_fill_param_lines(param))
    lines.append("    ]")
    lines.append(f'    args = lo._fill_args(node, params, "{modname}.{mname}")')
    lines.append(f'    opt_t = lo._opt_type(_t_class("{elem}"), node)')
    lines.append("    res = lo._opt_box(None, opt_t, span)")
    lines.append('    dest = tacc(res, "id")')
    lines.append(f'    hit = lo._abi_call("{modname}", "{mname}.hit", args, _t_leaf("bool"), "{symbol}_hit", span)')
    lines.append(
        f'    made = lo._abi_call("{modname}", "{mname}.make", args, tacc(opt_t, "elem"), "{symbol}_make", span)'
    )
    lines.append("    tag = _ir.setattr_stmt(")
    lines.append(
        '        dict_to_node(_name(dest, opt_t, span)), "_tag", '
        "dict_to_node(_ir_const_bool(True, span)), _mk_span(span)"
    )
    lines.append("    )")
    lines.append(
        '    val = _ir.setattr_stmt(dict_to_node(_name(dest, opt_t, span)), "_val", dict_to_node(made), _mk_span(span))'
    )
    lines.append(
        "    lo.prelude.append("
        "_ir.if_stmt(dict_to_node(hit), [dict_to_node(tag), dict_to_node(val)], [], _mk_span(span)))"
    )
    lines.append("    return res")
    return "\n".join(lines)


def _emit_optional_hit(modname: str, member: dict) -> str:
    """The positional hit-then-fill optional scalar shape.

    Unlike the match rows, the demonstrated environmental lookups reject
    keywords and evaluate their one positional argument in place. The hit
    probe still decides whether the get call fills the tagged optional cell.
    """
    mname = str(member["name"])
    elem = str(member["returns"]).removeprefix("optional:")
    symbol = str(member["symbol"])
    lines = [f"def {_member_fn(mname)}(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:"]
    lines.append("    lo._reject_keywords(node)")
    lines.append("    if len(node.args) != 1:")
    lines.append(f'        lo.fail(node, "PS2003", "{modname}.{mname} expects 1 argument(s)")')
    lines.append("    arg0 = lo._expr(node.args[0])")
    lines.append(f'    if tacc(tacc(arg0, "type"), "kind") != "{elem}":')
    lines.append(f'        lo.fail(node, "PS1003", "{modname}.{mname} takes {_type_label(elem)} arguments")')
    lines.append(f'    opt_t = lo._opt_type(_t_leaf("{elem}"), node)')
    lines.append("    res = lo._opt_box(None, opt_t, span)")
    lines.append('    dest = tacc(res, "id")')
    lines.append(f'    hit = lo._abi_call("{modname}", "{mname}.hit", [arg0], _t_leaf("bool"), "{symbol}_hit", span)')
    lines.append(
        f'    got = lo._abi_call("{modname}", "{mname}.get", [arg0], tacc(opt_t, "elem"), "{symbol}_get", span)'
    )
    lines.append("    tag = _ir.setattr_stmt(")
    lines.append(
        '        dict_to_node(_name(dest, opt_t, span)), "_tag", '
        "dict_to_node(_ir_const_bool(True, span)), _mk_span(span)"
    )
    lines.append("    )")
    lines.append(
        '    val = _ir.setattr_stmt(dict_to_node(_name(dest, opt_t, span)), "_val", dict_to_node(got), _mk_span(span))'
    )
    lines.append(
        "    lo.prelude.append("
        "_ir.if_stmt(dict_to_node(hit), [dict_to_node(tag), dict_to_node(val)], [], _mk_span(span)))"
    )
    lines.append("    return res")
    return "\n".join(lines)


def _emit_scalar_pair(modname: str, member: dict) -> str:
    """The one-scalar-in, two-runtime-halves tuple shape of modf/frexp."""
    mname = str(member["name"])
    second = _container_parts(str(member["returns"]), "tuple")[1]
    symbol = str(member["symbol"])
    lines = [f"def {_member_fn(mname)}(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:"]
    lines.append("    lo._reject_keywords(node)")
    lines.append("    if len(node.args) != 1:")
    lines.append(f'        lo.fail(node, "PS2003", "{modname}.{mname} expects 1 argument(s)")')
    lines.append("    arg0 = lo._expr(node.args[0])")
    lines.append('    if tacc(tacc(arg0, "type"), "kind") == "int":')
    lines.append("        arg0 = _cast_float(arg0, span)")
    lines.append('    if tacc(tacc(arg0, "type"), "kind") != "float":')
    message = f"{modname}.{mname} argument is " + "{_show(tacc(arg0, 'type'))}, expected float"
    lines.append(f'        lo.fail(node, "PS1003", f"{message}")')
    lines.extend(
        [
            "    first = lo._abi_call(",
            f'        "{modname}",',
            f'        "{mname}.first",',
            "        [arg0],",
            '        {"kind": "float"},',
            f'        "{symbol}_first",',
            "        span,",
            "    )",
        ]
    )
    lines.extend(
        [
            "    second = lo._abi_call(",
            f'        "{modname}",',
            f'        "{mname}.second",',
            "        [arg0],",
            f'        {{"kind": "{second}"}},',
            f'        "{symbol}_second",',
            "        span,",
            "    )",
        ]
    )
    lines.append("    return lo._materialize_tuple([first, second], span, node)")
    return "\n".join(lines)


def _emit_hash_constructor(modname: str, member: dict) -> str:
    """The zero-arg streaming constructor and one-arg fold-in shape."""
    mname = str(member["name"])
    algorithm = int(member["algorithm"])
    update_symbol = str(member["update_symbol"])
    class_name = str(member["returns"]).removeprefix("class:")
    lines = [f"def {_member_fn(mname)}(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:"]
    lines.append("    lo._reject_keywords(node)")
    lines.append("    if len(node.args) > 1:")
    lines.append(f'        lo.fail(node, "PS2003", "{modname}.{mname} expects 0 or 1 argument(s)")')
    lines.append("    if not node.args:")
    lines.extend(
        [
            "        return lo._abi_call(",
            f'            "{modname}",',
            f'            "{mname}",',
            f"            [_const_int({algorithm}, span)],",
            f'            _class("{class_name}"),',
            f'            "{member["symbol"]}",',
            "            span,",
            "        )",
        ]
    )
    lines.append("    data = lo._expr(node.args[0])")
    lines.append('    if _node_type_kind(data) not in {"str", "bytes"}:')
    lines.append(f'        lo.fail(node, "PS1003", "{modname}.{mname} argument is str or bytes")')
    lines.append('    h_t = lo._temp("hash").replace(".", "_")')
    lines.append('    d_t = lo._temp("hashd").replace(".", "_")')
    lines.append(f'    tset(lo.locals, h_t, _class("{class_name}"))')
    lines.append('    tset(lo.locals, d_t, tacc(data, "type"))')
    lines.extend(
        [
            "    new = lo._abi_call(",
            f'        "{modname}",',
            f'        "{mname}",',
            f"        [_const_int({algorithm}, span)],",
            f'        _class("{class_name}"),',
            f'        "{member["symbol"]}",',
            "        span,",
            "    )",
            "    lo.prelude.append(_assign(h_t, new, span))",
            "    lo.prelude.append(_assign(d_t, data, span))",
            "    update = lo._abi_call(",
            f'        "{modname}",',
            f'        "{class_name}.update",',
            f'        [_name(h_t, _class("{class_name}"), span), _name(d_t, tacc(data, "type"), span)],',
            '        {"kind": "none"},',
            f'        "{update_symbol}",',
            "        span,",
            "    )",
            "    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))",
            f'    return _name(h_t, _class("{class_name}"), span)',
        ]
    )
    return "\n".join(lines)


def _emit_positional_pure(modname: str, member: dict) -> str:
    """One positional-pure member body: reject keywords, count the args,
    lower each in place, constrain the kind, emit the ABI call. Carries the
    row's source identity into every fence message, per the spec's
    generated-code-debugging mitigation."""
    mname = str(member["name"])
    params = list(member.get("params", []))
    lines = [f"def {_member_fn(mname)}(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:"]
    lines.append("    lo._reject_keywords(node)")
    lines.append(f"    if len(node.args) != {len(params)}:")
    lines.append(f'        lo.fail(node, "PS2003", "{modname}.{mname} expects {len(params)} argument(s)")')
    args = []
    for index, param in enumerate(params):
        ptype = param["type"]
        arms = ptype if isinstance(ptype, list) else [ptype]
        lines.append(f"    arg{index} = lo._expr(node.args[{index}])")
        check: list[str] = []
        _emit_type_check(
            check,
            f"arg{index}",
            [str(arm) for arm in arms],
            modname,
            mname,
            member.get("diagnostic") == "fixed",
            bool(member.get("int_identity")) and index == 0,
        )
        lines.extend(check)
        args.append(f"arg{index}")
    returns = str(member["returns"])
    symbol = str(member.get("symbol", ""))
    emit_symbol = "" if member.get("lane") == "module" else symbol
    args_text = ", ".join(args)
    lines.extend(_abi_line(modname, mname, args_text, returns, emit_symbol))
    return "\n".join(lines)


def _emit_placed_pure(modname: str, member: dict) -> str:
    """The placed shape: `_place_nodes` binds positional and keyword
    spellings into the declared slots, then each slot is constrained per
    the row - a const param folds or defaults, a required param fences
    with the row's declared message when missing."""
    mname = str(member["name"])
    params = list(member.get("params", []))
    names = ", ".join(f'"{p["name"]}"' for p in params)
    lines = [f"def {_member_fn(mname)}(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:"]
    lines.append(f"    slots = lo._place_nodes(node, [{names}])")
    args = []
    missing_fence = member.get("fence") or {}
    for index, param in enumerate(params):
        ptype = param["type"]
        arms = ptype if isinstance(ptype, list) else [ptype]
        var = f"arg{index}"
        if not param.get("const") and param.get("default") is not None:
            default = param["default"]
            if isinstance(default, bool):
                const_spelling = f"_const_bool({default}, span)"
                member["_needs_bool_const"] = True
            elif isinstance(default, int):
                const_spelling = f"_const_int({default}, span)"
            elif isinstance(default, str):
                const_spelling = f'_const_text({default!r}, "str", span)'
                member["_needs_text_const"] = True
            else:
                raise ValueError(f"unsupported default literal {default!r}")
            lines.append(f"    if slots[{index}] is None:")
            lines.append(f"        {var} = {const_spelling}")
            lines.append("    else:")
            lines.append(f"        {var} = lo._expr(slots[{index}])")
            lines.append(f'    if tacc(tacc({var}, "type"), "kind") != "{arms[0]}":')
            lines.append(f'        lo.fail(node, "PS1003", "{modname}.{mname} {param["name"]} is {arms[0]}")')
        elif param.get("const") and param.get("default") is not None:
            lines.append(f"    if slots[{index}] is None:")
            lines.append(f"        {var} = _const_int({param['default']}, span)")
            lines.append("    else:")
            lines.append(f"        {var} = lo._expr(slots[{index}])")
            lines.append(
                f'        if not (tacc({var}, "kind") == "const" and tacc(tacc({var}, "type"), "kind") == "int"):'
            )
            lines.append(f'            lo.fail(node, "PS1003", "{modname}.{mname} count is a constant int")')
        else:
            if param.get("required"):
                message = str(missing_fence.get("message", f"{modname}.{mname} expects an argument"))
                lines.append(f"    if slots[{index}] is None:")
                lines.append(f'        lo.fail(node, "PS2003", "{message}")')
            lines.append(f"    {var} = lo._expr(slots[{index}])")
            check: list[str] = []
            _emit_type_check(
                check, var, [str(arm) for arm in arms], modname, mname, member.get("diagnostic") == "fixed"
            )
            lines.extend(check)
        args.append(var)
    returns = str(member["returns"])
    symbol = str(member.get("symbol", ""))
    emit_symbol = "" if member.get("lane") == "module" else symbol
    args_text = ", ".join(args)
    lines.extend(_abi_line(modname, mname, args_text, returns, emit_symbol))
    return "\n".join(lines)


def generatable(member: dict) -> bool:
    """The row classes below are the templates demonstrated by repetition:
    positional-pure, placed, kind-dispatch, fill, optional-hit and
    scalar-pair calls, plus the streaming hash constructors. Anything else
    stays handwritten until its own repetition demonstrates the template."""
    if member.get("emit") is False:
        return False
    if member.get("kind") != "function":
        return False
    if member.get("class") == "templated":
        # The kind-dispatch template: one or more cases, each carrying a
        # runtime symbol or the identity. Returns the input's own type or
        # a scalar. Anything richer stays handwritten (the escape class).
        cases = list(member.get("case", []))
        if not cases:
            return False
        for case in cases:
            if case.get("identity"):
                continue
            if not case.get("symbol"):
                return False
            returns = str(case.get("returns", "self"))
            if returns != "self" and returns not in {"int", "str", "bytes", "float", "bool"}:
                return False
        return True
    if member.get("class") == "hash-constructor":
        params = list(member.get("params", []))
        return bool(
            len(params) == 1
            and params[0].get("type") == "buf"
            and not params[0].get("const")
            and not params[0].get("required")
            and params[0].get("default") is None
            and _CLASS_TYPE.match(str(member.get("returns")))
            and isinstance(member.get("algorithm"), int)
            and not isinstance(member.get("algorithm"), bool)
            and member.get("symbol")
            and member.get("update_symbol")
            and member.get("probe")
        )
    if member.get("class") in {"optional-hit", "scalar-pair"}:
        params = list(member.get("params", []))
        want = "str" if member.get("class") == "optional-hit" else "float"
        returns = str(member.get("returns"))
        valid_returns = _OPTIONAL_HIT_TYPE.match(returns) if want == "str" else _PAIR_TYPE.match(returns)
        return bool(
            len(params) == 1
            and params[0].get("type") == want
            and not params[0].get("const")
            and not params[0].get("required")
            and params[0].get("default") is None
            and valid_returns
            and member.get("symbol")
            and member.get("probe")
        )
    if member.get("class") in {"fill", "optional-match"}:
        params = list(member.get("params", []))
        if not params:
            return False
        if not _fill_tail_is_contiguous(params):
            return False
        if any(param.get("const") or param.get("required") for param in params):
            return False
        scalar_params = {"int", "str", "bytes", "float", "bool"}
        for param in params:
            ptype = param.get("type")
            arms = ptype if isinstance(ptype, list) else [ptype]
            if len(arms) != 1 or str(arms[0]) not in scalar_params:
                return False
        returns = str(member.get("returns"))
        if member.get("class") == "optional-match":
            return bool(_OPTIONAL_CLASS_TYPE.match(returns) and member.get("symbol") and member.get("probe"))
        return returns in {"int", "str", "bytes", "float", "bool", "none", "list[str]"} or bool(
            _CLASS_TYPE.match(returns)
        )
    if member.get("class") != "pure":
        return False
    # The emit templates constrain scalar kinds plus the demonstrated
    # list[str] kind+elem and urllib.parse dictionary shapes.
    scalar = {
        "int",
        "str",
        "bytes",
        "float",
        "bool",
        "none",
        "list[str]",
        "dict[str,str]",
        "dict[str,list[str]]",
    }
    param_scalar = scalar | {"buf"}
    returns = str(member.get("returns"))
    if returns not in scalar and not _CLASS_TYPE.match(returns):
        return False
    params = list(member.get("params", []))
    for param in params:
        ptype = param.get("type")
        arms = ptype if isinstance(ptype, list) else [ptype]
        if any(str(arm) not in param_scalar and not _CLASS_TYPE.match(str(arm)) for arm in arms):
            return False
    # list[str] is demonstrated only in the positional and required-placed
    # branches. A defaulted list param and a mixed union need their own
    # spelling before the template claims them.
    has_list = any(
        str(arm) == "list[str]"
        for param in params
        for arm in (param.get("type") if isinstance(param.get("type"), list) else [param.get("type")])
    )
    if has_list and any(param.get("default") is not None for param in params):
        return False
    if any(isinstance(param.get("type"), list) and "list[str]" in param.get("type") for param in params):
        return False
    positional = all(not param.get("const") and param.get("default") is None for param in params)
    placed = all(
        (param.get("const") and param.get("default") is not None)
        or (param.get("required") and not param.get("const"))
        or (not param.get("const") and param.get("default") is not None)
        for param in params
    )
    return positional or placed


def emit_member(modname: str, member: dict) -> str:
    if member.get("class") == "templated":
        return _emit_kind_dispatch(modname, member)
    if member.get("class") == "fill":
        return _emit_fill_wave(modname, member)
    if member.get("class") == "optional-match":
        return _emit_optional_match(modname, member)
    if member.get("class") == "optional-hit":
        return _emit_optional_hit(modname, member)
    if member.get("class") == "scalar-pair":
        return _emit_scalar_pair(modname, member)
    if member.get("class") == "hash-constructor":
        return _emit_hash_constructor(modname, member)
    params = list(member.get("params", []))
    if any(param.get("const") or param.get("default") is not None for param in params):
        return _emit_placed_pure(modname, member)
    if any(param.get("required") for param in params) and len(params) == 1:
        return _emit_placed_pure(modname, member)
    return _emit_positional_pure(modname, member)


def generate_module(path: Path) -> str:
    """Emit the handler module for the rows of one module: the per-member
    bodies and the attr dispatcher the registry wires. Unsupported rows
    need no body - the dispatcher's fallthrough fence covers every attr
    the table does not lower."""
    rows = tomllib.loads(path.read_text())
    module = rows["module"]
    modname = str(module["name"])
    members = [m for m in rows.get("member", []) if generatable(m)]
    doc = str(module.get("doc", ""))
    header = f"GENERATED from lowering/{path.name} by scripts/gen_lowering.py - do not edit."
    body_members = "".join(emit_member(modname, member) for member in members)
    needs_const = any(
        member.get("class") not in {"fill", "optional-match"}
        and (param.get("const") or param.get("default") is not None)
        for member in members
        for param in member.get("params", [])
    )
    firstparty = []
    shared_imports = []
    if needs_const:
        all_params = [
            param
            for member in members
            if member.get("class") not in {"fill", "optional-match"}
            for param in member.get("params", [])
        ]
        if any(
            param.get("const") or (isinstance(param.get("default"), int) and not isinstance(param.get("default"), bool))
            for param in all_params
        ):
            shared_imports.append("_const_int")
        if any(isinstance(param.get("default"), bool) and not param.get("const") for param in all_params):
            shared_imports.append("_const_bool")
        if any(isinstance(param.get("default"), str) and not param.get("const") for param in all_params):
            shared_imports.append("_const_text")
        if not shared_imports:
            shared_imports = ["_const_int"]
    if "_cast_float(" in body_members:
        shared_imports.append("_cast_float")
    for helper in ("_const_int", "_const_bool", "_const_text", "_class", "_node_type_kind"):
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(helper)}\(", body_members):
            shared_imports.append(helper)
    if shared_imports:
        firstparty.append("from pyscriptc.restlower._shared import " + ", ".join(sorted(set(shared_imports))))
    core_imports = []
    if re.search(r"(?<![A-Za-z0-9_])_assign\(", body_members):
        core_imports.append("_assign")
    if "_show(" in body_members:
        core_imports.append("_show")
    if "_ir_const_bool(" in body_members:
        firstparty.append("from pyscriptc.lower._core import _const_bool as _ir_const_bool")
    if "_mk_span(" in body_members:
        core_imports.append("_mk_span")
    if "_name(" in body_members:
        core_imports.append("_name")
    if core_imports:
        firstparty.append("from pyscriptc.lower._core import " + ", ".join(sorted(core_imports)))
    if "_t_class(" in body_members or "_t_leaf(" in body_members:
        leaf_imports = []
        if "_t_class(" in body_members:
            leaf_imports.append("_t_class")
        if "_t_leaf(" in body_members:
            leaf_imports.append("_t_leaf")
        firstparty.append("from pyscriptc.lower._calls_more import " + ", ".join(sorted(leaf_imports)))
    if "_ir." in body_members:
        firstparty.append("from pyscriptc import _irnode as _ir")
    if "dict_to_node(" in body_members:
        firstparty.append("from pyscriptc.tirserde import dict_to_node")
    if "types_equal(" in body_members:
        firstparty.append("from pyscriptc.ir import types_equal")
    tacc_imports = []
    if "tacc(" in body_members:
        tacc_imports.append("tacc")
    if "tset(" in body_members:
        tacc_imports.append("tset")
    if tacc_imports:
        firstparty.append("from pyscriptc.tacc import " + ", ".join(tacc_imports))
    out = [
        f'"""{header}\n\n{modname} call lowering: {doc}\n"""',
        "",
        "from __future__ import annotations",
        "",
        "import ast",
        "from typing import Any",
        "",
    ]
    if firstparty:
        out += sorted(firstparty) + [""]
    out.append("")
    for member in members:
        out.append(emit_member(modname, member))
        out.append("")
        out.append("")
    out.append(
        f"def _{_module_key(modname)}_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:"
    )
    for index, member in enumerate(members):
        keyword = "if" if index == 0 else "elif"
        out.append(f'    {keyword} attr == "{member["name"]}":')
        out.append(f"        return {_member_fn(str(member['name']))}(lo, node, span)")
    out.append(f'    lo.fail(node, "PS2001", f"{modname}.{{attr}} is not in the lowered subset of {modname}")')
    out.append('    raise AssertionError("unreachable")')
    out.append("")
    return "\n".join(out)


def generate_registry_module(path: Path) -> str:
    """Emit the leaf metadata module of a registry row file.

    The emitter and import binder need these tables before lowering runs.
    Keeping them outside ``restlower`` avoids importing that package's lowering
    registry while the emitter itself is still being imported.
    """
    rows = tomllib.loads(path.read_text())
    module = rows["module"]
    members = [m for m in rows.get("member", []) if generatable(m)]
    header = f"GENERATED from lowering/{path.name} by scripts/gen_lowering.py - do not edit."
    out = [
        f'"""{header}\n\n{module["name"]} row metadata shared by the lowering and emitter planes.\n"""',
        "",
        "from __future__ import annotations",
        "",
        "from typing import Any",
        "",
    ]
    out.append("ROW_BINDABLE: frozenset[str] = frozenset(")
    out.append("    {")
    for member in members:
        if member.get("bindable", True):
            out.append(f'        "{member["name"]}",')
    out.append("    }")
    out.append(")")
    out.append("ROW_PREBAKED: frozenset[str] = frozenset(")
    out.append("    {")
    for member in members:
        if member.get("prebaked", True):
            out.append(f'        "{member["name"]}",')
    out.append("    }")
    out.append(")")
    out.append("ROW_RETURNS: dict[str, dict[str, Any]] = {")
    for member in members:
        out.append(f'    "{member["name"]}": {_type_expr(str(member["returns"]))},')
    out.append("}")
    out.append("ROW_SYMBOLS: dict[str, str] = {")
    for member in members:
        out.append(f'    "{member["name"]}": "{member.get("symbol", "")}",')
    out.append("}")
    out.append("ROW_PARAMS: dict[str, list[dict[str, Any]]] = {")
    for member in members:
        params = ", ".join(_type_expr(str(param["type"])) for param in member.get("params", []))
        out.append(f'    "{member["name"]}": [{params}],')
    out.append("}")
    out.append("")
    return "\n".join(out)


_TYPE_VAR = {
    "str": "s",
    "bytes": "b",
    "buf": "b",
    "int": "n",
    "float": "x",
    "bool": "t",
    "list[str]": "ss",
    "dict[str,str]": "ds",
    "dict[str,list[str]]": "dls",
}
_TYPE_LITERAL = {
    "str": "'ab'",
    "bytes": "b'ab'",
    "buf": "b'ab'",
    "int": "8",
    "float": "1.5",
    "bool": "True",
    "list[str]": "['ab']",
    "dict[str,str]": "{'a': 'ab'}",
    "dict[str,list[str]]": "{'a': ['ab']}",
}
_TYPE_CYCLE = ["str", "bytes", "int", "float", "bool"]


def _arms(param: dict) -> list:
    ptype = param.get("type")
    return list(ptype) if isinstance(ptype, list) else [ptype]


def _canonical_arg(param: dict, arm, modname: str) -> str:
    """The compile-positive probe argument of one parameter for one arm of
    its type. A const position takes the small literal, the way the
    constraint reads; every other scalar position takes the probe harness's
    typed variable (s/b/n/x/t) - a literal could const-fold and skip the
    very lowering path the probe exists to exercise. Class positions take
    the constructor expression the row vocabulary pins for that object."""
    text = str(arm)
    if _CLASS_TYPE.match(text):
        expr = _CLASS_PROBE_ARG.get((modname, text.removeprefix("class:")))
        if expr is None:
            raise ValueError(f"no class probe spelling for {modname}.{text}")
        return expr
    if param.get("const"):
        return _TYPE_LITERAL[text]
    return str(_TYPE_VAR[text])


def generate_probe_ok(modname: str, member: dict) -> list[str]:
    """The compile-positive probes of one function row (spec section 6):
    the call spelled per its signature, every positional slot filled with
    the canonical literal of its type. A param with a default is spelled
    explicitly - the constraint the row declares is what the probe exists
    to exercise; the default path is the smaller half of the contract.

    A multi-arm parameter type generates one spelling per arm: the type
    constraint of an arm no probe exercises is dead row content, and the
    lowering can drift per arm without the drift gate noticing."""
    params = list(member.get("params", []))
    spellings = [""]
    for param in params:
        spellings = [
            prefix + (", " if prefix else "") + _canonical_arg(param, arm, modname)
            for prefix in spellings
            for arm in _arms(param)
        ]
    # A none-returning member is a statement, not an assignment - the
    # annotation spelling `y: none = ...` fences PS1106 on the annotation
    # itself before the call's own semantics are ever probed.
    if str(member["returns"]) == "none":
        return [f"{modname}.{member['name']}({args})" for args in spellings]
    if (
        _OPTIONAL_CLASS_TYPE.match(str(member["returns"]))
        or _OPTIONAL_HIT_TYPE.match(str(member["returns"]))
        or _PAIR_TYPE.match(str(member["returns"]))
    ):
        return [str(member["probe"])]
    if _CLASS_TYPE.match(str(member["returns"])):
        # A class return has no assignment spelling; the row carries the
        # memberwise probe explicitly (spec: the object-vocabulary rows
        # document their probe rather than derive it).
        return [str(member["probe"])]
    return [f"y: {member['returns']} = {modname}.{member['name']}({args})" for args in spellings]


def generate_probe_no_type(modname: str, member: dict) -> list[tuple[str, str, str]]:
    """The type-negative probes of one function row: each typed parameter
    spelled with the probe harness's variable of a type the row does not
    declare, every other parameter canonical. The first cycle type no arm
    admits is the wrong one, so the probe is never a right answer in
    disguise (an int param probed with bool, which CPython accepts, does
    not happen - bool follows int in the cycle, never precedes it)."""
    out: list[tuple[str, str, str]] = []
    params = list(member.get("params", []))
    for index, param in enumerate(params):
        arms = {str(arm) for arm in _arms(param)}
        covered = {"str", "bytes"} if arms == {"buf"} else arms
        wrong = next((t for t in _TYPE_CYCLE if t not in covered), None)
        if wrong is None:
            continue
        args = []
        for other_index, other in enumerate(params):
            arm = _arms(other)[0]
            args.append(_canonical_arg(other, arm, modname) if other_index != index else str(_TYPE_VAR[wrong]))
        label = f"{modname}.{member['name']} {param['name']} of wrong type"
        if (
            str(member["returns"]) == "none"
            or _CLASS_TYPE.match(str(member["returns"]))
            or _OPTIONAL_HIT_TYPE.match(str(member["returns"]))
            or _PAIR_TYPE.match(str(member["returns"]))
        ):
            # The fence fires on the argument type before any use of the
            # result, so the negative needs no annotation - and a class
            # return has no annotation spelling anyway.
            snippet = f"{modname}.{member['name']}({', '.join(args)})"
        else:
            snippet = f"y: {member['returns']} = {modname}.{member['name']}({', '.join(args)})"
        out.append((label, snippet, "PS1003"))
    return out


def generate_probe_no_unsupported(modname: str, member: dict) -> tuple[str, str, str]:
    """The negative probe of an unsupported row: the member spelled as a
    call must fence with the row's declared code."""
    label = f"{modname}.{member['name']} is outside the subset"
    snippet = f"y = {modname}.{member['name']}()"
    code = str((member.get("fence") or {}).get("code", "PS2001"))
    return (label, snippet, code)


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "validate"
    if command == "generate":
        rows_dir = Path(argv[2]) if len(argv) > 2 else LOWERING
        for path in sorted(rows_dir.glob("*.toml")):
            if path.name == "features.toml":
                continue
            rows = tomllib.loads(path.read_text())
            modname = str(rows["module"]["name"])
            members = [m for m in rows.get("member", []) if generatable(m)]
            # A function row that neither generates nor opts out with
            # emit = false is ambiguous - mixed-shape modules keep their
            # handwritten handler this increment, and the explicit key is
            # how a row declares the fixed lane or a handwritten handler
            # serves it.
            ambiguous = [
                m
                for m in rows.get("member", [])
                if m.get("kind") == "function" and not generatable(m) and m.get("emit") is not False
            ]
            if ambiguous or not members:
                continue
            target = ROOT / "src" / "pyscriptc" / "restlower" / f"_gen_{_module_key(modname)}.py"
            target.write_text(generate_module(path))
            print(f"generated {target.relative_to(ROOT)}")
            if rows["module"].get("registry"):
                metadata = ROOT / "src" / "pyscriptc" / f"_rows_{_module_key(modname)}.py"
                metadata.write_text(generate_registry_module(path))
                print(f"generated {metadata.relative_to(ROOT)}")
        return 0
    if command != "validate":
        print(f"gen_lowering: unknown command {command!r} (validate, generate)", file=sys.stderr)
        return 2
    rows_dir = Path(argv[2]) if len(argv) > 2 else LOWERING
    errors: list[str] = []
    rows_files = [p for p in sorted(rows_dir.glob("*.toml")) if p.name != "features.toml"]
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
