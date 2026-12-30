# SPDX-License-Identifier: Apache-2.0
"""The runtime-ABI ownership table is complete at the MIR boundary.

`runtime-abi.json` is the seam contract of issue #2359: emitted code and
the runtime meet there, so an ownership annotation that exists only in a
review comment rots. This test keeps the table enumerable in both
directions that matter for the MIR lane: the row shape is machine-checked,
and every runtime symbol named by `mirlower.py` has a row before the lane
can emit it.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

C_TYPE = r"(?:Ps\w+|void|int64_t|int32_t|uint64_t|uint32_t|int|char|double|bool|size_t|PyObject|signed|unsigned)"
C_DEF = re.compile(C_TYPE + r"[\s\*]+(ps_\w+)\s*\(([^;{]*)\)\s*\{", re.M)
ZIG_DEF = re.compile(r"pub fn (ps_\w+)\s*\((.*?)\)\s*callconv", re.S)

ROOT = Path(__file__).resolve().parents[1]
ABI = ROOT / "src" / "pyscriptc" / "runtime" / "runtime-abi.json"
MIRLOWER = ROOT / "src" / "pyscriptc" / "mirlower.py"
EMIT = ROOT / "src" / "pyscriptc" / "emit"
LOWER = ROOT / "src" / "pyscriptc" / "lower"

PARAM_OWNERSHIP = {"borrowed", "consumed", "plain"}
RETURN_OWNERSHIP = {"owned", "borrowed", "plain", "none", "immortal"}
RUNTIME_SYMBOL = re.compile(r"ps_[A-Za-z0-9_]+")


def _table() -> dict[str, dict]:
    data = json.loads(ABI.read_text(encoding="utf-8"))
    assert data["$schema"] == "runtime-abi/v1"
    symbols = data["symbols"]
    assert isinstance(symbols, dict) and symbols
    return symbols


def _mirlower_runtime_symbols() -> set[str]:
    """The `ps_*` spellings visible to the MIR lowering walk.

    Most are string constants in comparisons or table lookups, so an AST
    walk is enough and imports none of the compiler. Two spellings are not
    rows by themselves: `ps_list_push` is a compile-time pseudo-symbol that
    lowers to `MIR_SEQPUSH` before runtime emission, and `ps_seq_sort_` is
    the prefix test for the three concrete sort symbols.
    """
    tree = ast.parse(MIRLOWER.read_text(encoding="utf-8"), filename=str(MIRLOWER))
    symbols: set[str] = set()

    class Constants(ast.NodeVisitor):
        def visit_Constant(self, node: ast.Constant) -> None:
            value = node.value
            if isinstance(value, str) and RUNTIME_SYMBOL.fullmatch(value):
                symbols.add(value)

    Constants().visit(tree)
    symbols.discard("ps_list_push")
    if "ps_seq_sort_" in symbols:
        symbols.remove("ps_seq_sort_")
        symbols.update({"ps_seq_sort_i64", "ps_seq_sort_f64", "ps_seq_sort_buf"})
    return symbols


def _direct_runtime_symbols() -> set[str]:
    """The runtime symbols the direct LLVM emitter declares.

    `_abi_decl` is always a method call in the emitter mixins, so the AST
    walk keys on the attribute name rather than importing the compiler.
    """
    symbols: set[str] = set()

    def add_constant(node: ast.AST, index: int) -> None:
        if not isinstance(node, ast.Call) or len(node.args) <= index:
            return
        value = node.args[index]
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            if RUNTIME_SYMBOL.fullmatch(value.value):
                symbols.add(value.value)

    for path in sorted(EMIT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_abi_decl":
                add_constant(node, 0)
    for path in sorted(LOWER.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_abi_call":
                add_constant(node, 4)
    return symbols


def _runtime_arities() -> dict[str, int]:
    """The implementation arity of each runtime definition, C and Zig.

    This is intentionally independent of the emitter's own declare-arity
    test: the contract table must describe the function the linker actually
    provides, even when an emitter declaration is generated dynamically.
    """
    arities: dict[str, int] = {}
    runtime = ROOT / "src" / "pyscriptc" / "runtime"
    for path in sorted(runtime.glob("*.c")):
        text = path.read_text(encoding="utf-8")
        for match in C_DEF.finditer(text):
            params = [p for p in match.group(2).split(",") if p.strip() and p.strip() != "void"]
            arities.setdefault(match.group(1), len(params))
    for path in sorted(runtime.glob("*.zig")):
        text = path.read_text(encoding="utf-8")
        for match in ZIG_DEF.finditer(text):
            params = [p for p in match.group(2).split(",") if p.strip()]
            arities.setdefault(match.group(1), len(params))
    return arities


def test_runtime_abi_rows_have_the_v1_shape() -> None:
    problems: list[str] = []
    for name, row in sorted(_table().items()):
        if set(row) != {"params", "return", "notes"}:
            problems.append(f"{name}: row keys are {sorted(row)}, expected params/return/notes")
            continue
        if not isinstance(row["notes"], str) or not row["notes"].strip():
            problems.append(f"{name}: missing the ownership notes")
        params = row["params"]
        ret = row["return"]
        if not isinstance(params, dict):
            problems.append(f"{name}: params is not an object")
            continue
        for param_name, param in sorted(params.items()):
            if set(param) != {"type", "ownership"}:
                problems.append(f"{name}.{param_name}: parameter keys are {sorted(param)}")
                continue
            if not isinstance(param["type"], str) or not param["type"]:
                problems.append(f"{name}.{param_name}: missing the type")
            if param["ownership"] not in PARAM_OWNERSHIP:
                problems.append(f"{name}.{param_name}: unknown ownership {param['ownership']!r}")
        if set(ret) != {"type", "ownership"}:
            problems.append(f"{name}.return: keys are {sorted(ret)}")
            continue
        if not isinstance(ret["type"], str) or not ret["type"]:
            problems.append(f"{name}.return: missing the type")
        if ret["ownership"] not in RETURN_OWNERSHIP:
            problems.append(f"{name}.return: unknown ownership {ret['ownership']!r}")
    assert not problems, "\n".join(problems)


def test_every_mir_runtime_symbol_has_an_ownership_row() -> None:
    symbols = _mirlower_runtime_symbols()
    rows = _table()
    assert len(symbols) > 50, f"the MIR surface audit should see the runtime lane, found {len(symbols)}"
    missing = sorted(symbols - set(rows))
    assert not missing, "MIR runtime symbols missing runtime-abi ownership rows: " + ", ".join(missing)


def test_mir_runtime_rows_match_implementation_arity() -> None:
    rows = _table()
    arities = _runtime_arities()
    symbols = _mirlower_runtime_symbols()
    missing_definitions = sorted(symbols - set(arities))
    assert not missing_definitions, "MIR runtime symbols with no runtime definition: " + ", ".join(missing_definitions)
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)


def test_direct_object_layout_runtime_symbols_have_ownership_rows() -> None:
    symbols = {"ps_seq_push", "ps_copy_deep", "ps_layout_register"}
    direct = _direct_runtime_symbols()
    missing_from_emitter = sorted(symbols - direct)
    assert not missing_from_emitter, "object-layout symbols absent from direct emitter: " + ", ".join(
        missing_from_emitter
    )
    rows = _table()
    missing = sorted(symbols - set(rows))
    assert not missing, "direct object-layout symbols missing runtime-abi ownership rows: " + ", ".join(missing)
    arities = _runtime_arities()
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)


def test_direct_island_runtime_symbols_have_ownership_rows() -> None:
    symbols = {name for name in _direct_runtime_symbols() if name.startswith("ps_island_")}
    assert len(symbols) >= 19, f"the island audit should see the trampoline family, found {len(symbols)}"
    rows = _table()
    missing = sorted(symbols - set(rows))
    assert not missing, "direct island symbols missing runtime-abi ownership rows: " + ", ".join(missing)
    arities = _runtime_arities()
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)


def test_direct_numeric_runtime_symbols_have_ownership_rows() -> None:
    symbols = {
        "ps_f64_str",
        "ps_float_from_str",
        "ps_float_hex",
        "ps_float_is_integer",
        "ps_float_ratio",
        "ps_i64_lex",
        "ps_i64_str",
        "ps_int_is_integer",
        "ps_int_ratio",
        "ps_int_to_bytes",
    }
    direct = _direct_runtime_symbols()
    missing_from_compiler = sorted(symbols - direct)
    assert not missing_from_compiler, "numeric symbols absent from compiler audit: " + ", ".join(missing_from_compiler)
    rows = _table()
    missing = sorted(symbols - set(rows))
    assert not missing, "direct numeric symbols missing runtime-abi ownership rows: " + ", ".join(missing)
    arities = _runtime_arities()
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)


def test_direct_string_runtime_symbols_have_ownership_rows() -> None:
    symbols = {
        "ps_repr_quoted",
        "ps_str_cmp",
        "ps_str_counts",
        "ps_str_expandtabs",
        "ps_str_get",
        "ps_str_isascii",
        "ps_str_isidentifier",
        "ps_str_join",
        "ps_str_replace",
        "ps_str_replace_count",
        "ps_str_split_m",
        "ps_str_strip_chars",
    }
    direct = _direct_runtime_symbols()
    missing_from_compiler = sorted(symbols - direct)
    assert not missing_from_compiler, "string symbols absent from compiler audit: " + ", ".join(missing_from_compiler)
    rows = _table()
    missing = sorted(symbols - set(rows))
    assert not missing, "direct string symbols missing runtime-abi ownership rows: " + ", ".join(missing)
    arities = _runtime_arities()
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)


def test_direct_bytes_runtime_symbols_have_ownership_rows() -> None:
    symbols = {
        "ps_ba_clear",
        "ps_ba_copy_of",
        "ps_ba_eq",
        "ps_ba_eq_bytes",
        "ps_ba_extend_buf",
        "ps_ba_get",
        "ps_ba_hex",
        "ps_buf_hex",
        "ps_buf_strip",
        "ps_buf_strip_chars",
        "ps_bytes_encode",
        "ps_bytes_eq_ba",
        "ps_bytes_of_ba",
        "ps_int_frombytes",
    }
    direct = _direct_runtime_symbols()
    missing_from_compiler = sorted(symbols - direct)
    assert not missing_from_compiler, "bytes symbols absent from compiler audit: " + ", ".join(missing_from_compiler)
    rows = _table()
    missing = sorted(symbols - set(rows))
    assert not missing, "direct bytes symbols missing runtime-abi ownership rows: " + ", ".join(missing)
    arities = _runtime_arities()
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)


def test_direct_regex_runtime_symbols_have_ownership_rows() -> None:
    symbols = {
        "ps_match_end",
        "ps_match_group",
        "ps_match_group_hit",
        "ps_match_start",
        "ps_re_findall_groups",
        "ps_re_search_hit",
        "ps_re_subn",
    }
    direct = _direct_runtime_symbols()
    missing_from_compiler = sorted(symbols - direct)
    assert not missing_from_compiler, "regex symbols absent from compiler audit: " + ", ".join(missing_from_compiler)
    rows = _table()
    missing = sorted(symbols - set(rows))
    assert not missing, "direct regex symbols missing runtime-abi ownership rows: " + ", ".join(missing)
    arities = _runtime_arities()
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)


def test_direct_datetime_runtime_symbols_have_ownership_rows() -> None:
    symbols = {
        "ps_date_iso",
        "ps_delta_add",
        "ps_delta_neg",
        "ps_dt_replace",
        "ps_dt_replace_strip",
        "ps_dt_replace_tz",
        "ps_dt_str",
        "ps_td_str",
        "ps_tod_iso",
        "ps_tz_str",
    }
    direct = _direct_runtime_symbols()
    missing_from_compiler = sorted(symbols - direct)
    assert not missing_from_compiler, "datetime symbols absent from compiler audit: " + ", ".join(missing_from_compiler)
    rows = _table()
    missing = sorted(symbols - set(rows))
    assert not missing, "direct datetime symbols missing runtime-abi ownership rows: " + ", ".join(missing)
    arities = _runtime_arities()
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)


def test_direct_process_runtime_symbols_have_ownership_rows() -> None:
    symbols = {
        "ps_argv_get",
        "ps_argv_init",
        "ps_env_has",
        "ps_os_env_setdefault",
        "ps_os_environ_copy",
        "ps_os_getenv",
        "ps_os_getenv_or",
        "ps_os_setenv",
    }
    direct = _direct_runtime_symbols()
    missing_from_compiler = sorted(symbols - direct)
    assert not missing_from_compiler, "process symbols absent from compiler audit: " + ", ".join(missing_from_compiler)
    rows = _table()
    missing = sorted(symbols - set(rows))
    assert not missing, "direct process symbols missing runtime-abi ownership rows: " + ", ".join(missing)
    arities = _runtime_arities()
    mismatches = [
        f"{name}: implementation takes {arities[name]} parameters, the ownership row has {len(rows[name]['params'])}"
        for name in sorted(symbols)
        if arities[name] != len(rows[name]["params"])
    ]
    assert not mismatches, "\n".join(mismatches)
