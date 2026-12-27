"""The CPython ctypes binding generator for compiled shared libraries.

`pyscriptc compile ... --emit binding` compiles the module plus runtime into a
shared library (`.so`, `.dylib`, `.dll`) and emits `<name>_binding.py` beside it.
The generated loader module uses `ctypes.CDLL` to expose the module's typed
public functions directly to CPython without requiring `Python.h` or CPython
extension modules.

ABI v1 scope: top-level functions with int, float, bool, str and bytes
parameters and returns (plus None returns). Unsupported functions, classes and
methods are skipped with a named note in the generated module docstring and a
nonzero count in the compile summary.
"""

from __future__ import annotations

import sys
from typing import Any

from pyscriptc.emit._ir import (
    _const_text,
    _fn_symbol,
    _has,
    _items,
    _kind,
    _kind_or_none,
    _maybe_node_kind,
    _node_name,
    _opt_default,
    _opt_record,
    _opt_str,
    _opt_str_or_none,
    _type_of,
)
from pyscriptc.tacc import tget, thas

_SUPPORTED_PARAM_KINDS = frozenset({"int", "float", "bool", "str", "bytes"})
_SUPPORTED_RETURN_KINDS = frozenset({"int", "float", "bool", "none", "str", "bytes"})

_CTYPES_TYPE_MAP = {
    "int": "ctypes.c_int64",
    "float": "ctypes.c_double",
    "bool": "ctypes.c_bool",
    "none": "None",
    "str": "_PsStr",
    "bytes": "_PsStr",
}

_PY_TYPE_MAP = {
    "int": "int",
    "float": "float",
    "bool": "bool",
    "none": "None",
    "str": "str",
    "bytes": "bytes",
}

# The C types the shim wrapper and the guard callback use for each supported
# kind. They are the ABI spelling of the LLVM types (`i64`, `double`, `i1`,
# `void`): a C `bool` is i1 in the IR too, so a `_Bool` parameter matches the
# emitted signature.
_C_TYPE_MAP = {
    "int": "int64_t",
    "float": "double",
    "bool": "bool",
    "none": "void",
    "str": "ps_bind_str",
    "bytes": "ps_bind_str",
}

_C_ZERO_MAP = {
    "int": "0",
    "float": "0.0",
    "bool": "false",
    "str": "(ps_bind_str){0, NULL, 0, 0}",
    "bytes": "(ps_bind_str){0, NULL, 0, 0}",
}


def shared_library_suffix(target: str | None = None) -> str:
    """The shared library file extension for the host or target triple."""
    if target:
        if thas(target, "windows"):
            return ".dll"
        if thas(target, "macos") or thas(target, "darwin") or thas(target, "apple"):
            return ".dylib"
        return ".so"
    if sys.platform == "darwin":
        return ".dylib"
    if sys.platform == "win32":
        return ".dll"
    return ".so"


def shared_library_name(stem: str, target: str | None = None) -> str:
    """The default shared library filename for a module stem."""
    suffix = shared_library_suffix(target)
    if suffix == ".dll":
        return f"{stem}.dll"
    return f"lib{stem}{suffix}"


def _render_type(t: dict[str, Any]) -> str:
    """Render an IR type dictionary into human-readable type syntax."""
    kind: str = _kind_or_none(t) or "unknown"
    if kind == "int":
        return "int"
    if kind == "float":
        return "float"
    if kind == "bool":
        return "bool"
    if kind == "str":
        return "str"
    if kind == "bytes":
        return "bytes"
    if kind == "none":
        return "None"
    if kind == "list":
        elem = _opt_record(t, "elem")
        empty_elem: dict[str, Any] = {}
        return f"list[{_render_type(elem if elem is not None else empty_elem)}]"
    if kind == "dict":
        key = _opt_record(t, "key")
        val = _opt_record(t, "val")
        empty_item: dict[str, Any] = {}
        key_str = _render_type(key if key is not None else empty_item)
        val_str = _render_type(val if val is not None else empty_item)
        return f"dict[{key_str}, {val_str}]"
    if kind == "class":
        name = _opt_str(t, "name")
        return name if name else "class"
    return kind


def _python_const_repr(typ: dict[str, Any], raw_val: str) -> str:
    """Format a default constant value for Python source code."""
    kind = _kind_or_none(typ)
    if kind == "int":
        return repr(int(raw_val))
    if kind == "float":
        return repr(float(raw_val))
    if kind == "bool":
        if isinstance(raw_val, str):
            val = raw_val.lower() in ("true", "1")
        else:
            val = bool(raw_val)
        return repr(val)
    if kind == "bytes":
        return "b" + repr(raw_val)
    return repr(raw_val)


def analyze_binding(
    module: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """Inspect lowered module functions and classes for binding compatibility.

    Returns `(emitted_functions, skipped_items)`, where each skipped item is a
    pair of `(name, reason)`.
    """
    emitted: list[dict[str, Any]] = []
    skipped: list[tuple[str, str]] = []
    entry = _opt_str_or_none(module, "entry")

    for fn in _items(module, "functions"):
        name = _node_name(fn)
        # Skip compiler-synthesized standalone entry functions without params
        if name in ("main", "__entry__") and name == entry and not _items(fn, "params"):
            continue

        # Nested functions have an environment pointer or a dot in the name
        if _has(fn, "env") or thas(name, "."):
            skipped.append((name, "nested function cannot be exported as a top-level binding"))
            continue

        reasons: list[str] = []
        for param in _items(fn, "params"):
            ptyp = _opt_record(param, "type")
            pkind = _kind_or_none(ptyp) if ptyp is not None else None
            if pkind is None or pkind not in _SUPPORTED_PARAM_KINDS:
                empty_ptyp: dict[str, Any] = {}
                rendered = _render_type(ptyp if ptyp is not None else empty_ptyp)
                pname = _opt_str(param, "name")
                if pkind == "str" or pkind == "bytes":
                    reasons.append(
                        f"parameter {pname!r} has unsupported type '{rendered}' "
                        "(str/bytes C ABI not stabilized for bindings)"
                    )
                else:
                    reasons.append(f"parameter {pname!r} has unsupported type '{rendered}'")

        rtyp = _opt_record(fn, "returnType")
        rkind = _kind_or_none(rtyp) if rtyp is not None else None
        if rkind is None or rkind not in _SUPPORTED_RETURN_KINDS:
            empty_rtyp: dict[str, Any] = {}
            rendered = _render_type(rtyp if rtyp is not None else empty_rtyp)
            if rkind == "str" or rkind == "bytes":
                reasons.append(
                    f"return type has unsupported type '{rendered}' (str/bytes C ABI not stabilized for bindings)"
                )
            else:
                reasons.append(f"return type has unsupported type '{rendered}'")

        if reasons:
            skipped.append((name, "; ".join(reasons)))
        else:
            emitted.append(fn)

    for cls in _items(module, "classes"):
        cls_name = _opt_str_or_none(cls, "name")
        if cls_name == "BytesIO" or cls_name == "TextIO":
            continue
        skipped.append((_node_name(cls), "classes are not exported in the first-cut ctypes binding"))

    return emitted, skipped


def island_binding_violations(emitted: list[dict[str, Any]], plane_map: dict[str, Any] | None) -> list[tuple[str, str]]:
    """The exported calls that would cross into the embedded-CPython plane.

    Foreign bindings are zero-island by contract: a host language cannot inherit
    the island's GIL, object ownership or interpreter lifecycle accidentally.
    """
    if not plane_map:
        return []
    violations: list[tuple[str, str]] = []
    demoted: dict[str, str] = tget(plane_map, "demotedBy") or {}
    if tget(plane_map, "moduleTopLevel") == "island":
        reason = tget(demoted, "<module>", "the module top level routes to the island")
        violations.append(("<module>", reason))
    plane_functions = _opt_record(plane_map, "functions")
    planes: dict[str, str] = plane_functions if plane_functions is not None else {}
    for fn in emitted:
        name = _node_name(fn)
        if planes.get(name) == "island":
            violations.append((name, demoted.get(name, "the function routes to the island")))
    return violations


def filter_island_exports(
    emitted: list[dict[str, Any]], plane_map: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """Split the exportable functions into the native survivors and the island drops.

    The binding seam is zero-island by contract and refuses; the library
    archive is island-tolerant by design (#2368), so an island-routed
    function drops out of its export list with a note instead. A `<module>`
    top-level violation does not drop anything: the archive carries the
    island runtime and the module entry runs fine inside it.
    """
    violations = island_binding_violations(emitted, plane_map)
    dropped = [(name, reason) for name, reason in violations if name != "<module>"]
    names = {name for name, _ in dropped}
    kept = [fn for fn in emitted if _node_name(fn) not in names]
    return kept, dropped


def shim_symbol(name: str) -> str:
    """The C symbol of the guarded wrapper for an exported function.

    The wrapper carries its own name so the emitted function keeps its symbol
    (and any declared FFI caller keeps resolving); the loader module calls this
    one instead. The index-free spelling keeps the name greppable in the
    library, and a name that is not a C identifier (a Unicode Python
    identifier) is hex-escaped byte by byte.
    """
    return f"ps_bind__{_safe_symbol(name)}"


def _safe_symbol(name: str) -> str:
    """The C-identifier spelling of a Python export name."""
    return "".join(ch if ch.isascii() and (ch.isalnum() or ch == "_") else f"_u{ord(ch):x}_" for ch in name)


def export_symbol(name: str) -> str:
    """The stable host-facing C symbol for an exported function."""
    return f"ps_export_{_safe_symbol(name)}"


def export_symbols(emitted: list[dict[str, Any]]) -> list[str]:
    """The exported C symbols of one analyzed binding surface."""
    return [export_symbol(_node_name(fn)) for fn in emitted]


def target_symbol(name: str) -> str:
    """The stable scalar-ABI LLVM wrapper symbol for an exported function."""
    return f"ps_bind_target_{name}"


def render_binding_llvm_shim(emitted: list[dict[str, Any]]) -> str:
    """Generate LLVM target wrappers with a stable scalar C ABI.

    The compiled user functions carry the compiler's internal aggregate
    calling convention. That convention is target-dependent once it reaches
    machine code, so the C guard never calls it directly: these LLVM wrappers
    reconstruct `%ps.str` values from explicit scalar arguments and spill
    aggregate returns through a caller-supplied pointer.
    """
    chunks: list[str] = []
    for fn in emitted:
        name = _node_name(fn)
        source_symbol = _fn_symbol(name)
        params = _items(fn, "params")
        rtyp = _opt_record(fn, "returnType")
        ret_kind = _kind_or_none(rtyp) if rtyp is not None else None
        if ret_kind is None:
            ret_kind = "none"
        llvm_ret = {
            "int": "i64",
            "float": "double",
            "bool": "i1",
            "none": "void",
            "str": "%ps.str",
            "bytes": "%ps.str",
        }[ret_kind]
        wrapper_ret = "void" if ret_kind in ("str", "bytes") else llvm_ret
        scalar_types = {"int": "i64", "float": "double", "bool": "i1"}
        target_parts: list[str] = []
        if ret_kind in ("str", "bytes"):
            target_parts.append("ptr %out")
        for i, param in enumerate(params):
            pkind = _kind(_type_of(param))
            if pkind in ("str", "bytes"):
                target_parts.extend((f"i64 %p{i}_len", f"ptr %p{i}_data", f"i64 %p{i}_nchars", f"i32 %p{i}_flags"))
            else:
                target_parts.append(f"{scalar_types[pkind]} %p{i}")
        call_parts: list[str] = []
        prologue: list[str] = []
        for i, param in enumerate(params):
            pkind = _kind(_type_of(param))
            scalar = scalar_types.get(pkind)
            if scalar is not None:
                call_parts.append(f"{scalar} %p{i}")
            else:
                prologue.extend(
                    (
                        f"  %s{i}a = insertvalue %ps.str poison, i64 %p{i}_len, 0",
                        f"  %s{i}b = insertvalue %ps.str %s{i}a, ptr %p{i}_data, 1",
                        f"  %s{i}c = insertvalue %ps.str %s{i}b, i64 %p{i}_nchars, 2",
                        f"  %s{i}d = insertvalue %ps.str %s{i}c, i32 %p{i}_flags, 3",
                    )
                )
                call_parts.append(f"%ps.str %s{i}d")
        sig = ", ".join(target_parts) if target_parts else ""
        call = ", ".join(call_parts) if call_parts else ""
        lines = [f"define {wrapper_ret} @{target_symbol(name)}({sig}) {{", "entry:"]
        lines.extend(prologue)
        if ret_kind == "none":
            lines.append(f"  call void @{source_symbol}({call})")
            lines.append("  ret void")
        elif ret_kind in ("str", "bytes"):
            lines.append(f"  %r = call %ps.str @{source_symbol}({call})")
            lines.extend(
                (
                    "  %r0 = extractvalue %ps.str %r, 0",
                    "  %r1 = extractvalue %ps.str %r, 1",
                    "  %r2 = extractvalue %ps.str %r, 2",
                    "  %r3 = extractvalue %ps.str %r, 3",
                    "  %o0 = getelementptr %ps.str, ptr %out, i32 0, i32 0",
                    "  store i64 %r0, ptr %o0",
                    "  %o1 = getelementptr %ps.str, ptr %out, i32 0, i32 1",
                    "  store ptr %r1, ptr %o1",
                    "  %o2 = getelementptr %ps.str, ptr %out, i32 0, i32 2",
                    "  store i64 %r2, ptr %o2",
                    "  %o3 = getelementptr %ps.str, ptr %out, i32 0, i32 3",
                    "  store i32 %r3, ptr %o3",
                    "  ret void",
                )
            )
        else:
            lines.append(f"  %r = call {llvm_ret} @{source_symbol}({call})")
            lines.append(f"  ret {llvm_ret} %r")
        lines.append("}")
        chunks.append("\n".join(lines))
    return "\n\n".join(chunks) + ("\n" if chunks else "")


def render_binding_shim(module_name: str, emitted: list[dict[str, Any]]) -> str:
    """Generate the C shim that runs every exported call under an exception guard.

    A raise inside a compiled function unwinds with `longjmp`. Entered through
    ctypes there is no handler on the far side of the C ABI, so the runtime
    reports the exception and exits the host process. Each exported function
    gets a wrapper whose body is a single call to `ps_bind_guard`, which runs
    the real function under a `setjmp` frame and parks the record when it
    raises; the loader module then raises the matching Python exception.
    """
    lines: list[str] = []
    lines.append("/* The C ABI exception guard for a pyscriptc shared library.")
    lines.append("")
    lines.append(f"   Generated by `pyscriptc compile --emit binding` for {module_name}.")
    lines.append("   Each exported function is wrapped: the call runs under a setjmp frame")
    lines.append("   in the runtime, so a raise unwinds to the guard at the ABI edge instead")
    lines.append("   of through the ctypes frame, where no handler exists and the process")
    lines.append("   would report the exception and exit. The guard parks the record and")
    lines.append(f"   {module_name}_binding.py turns it into a Python exception.")
    lines.append("*/")
    lines.append("")
    lines.append("#include <stdbool.h>")
    lines.append("#include <stddef.h>")
    lines.append("#include <stdint.h>")
    lines.append("#include <stdlib.h>")
    lines.append("#include <string.h>")
    lines.append("")
    lines.append("/* The export surface keeps default visibility even when the objects")
    lines.append("   compile into a `-fvisibility=hidden` archive (`--emit lib`, #2368):")
    lines.append("   these are exactly the symbols the consumer is meant to call. */")
    lines.append('#define PS_BIND_VIS __attribute__((visibility("default")))')
    lines.append("")
    lines.append('#include "ps_rt.h"')
    lines.append('#include "ps_rc.h"')
    lines.append("")
    lines.append("/* The public ABI v1 buffer carrier. It matches the emitted `%ps.str`")
    lines.append("   aggregate: byte length, data pointer, code-point count and flags.")
    lines.append("   Input buffers are copied into runtime-owned immutable storage because")
    lines.append("   the compiled runtime may retain a value; result buffers are copied into")
    lines.append("   caller-owned storage allocated with ps_bind_alloc and released with ps_bind_free. */")
    lines.append("typedef struct {")
    lines.append("    int64_t len;")
    lines.append("    char *data;")
    lines.append("    int64_t nchars;")
    lines.append("    int32_t flags;")
    lines.append("} ps_bind_str;")
    lines.append("")
    lines.append("static ps_bind_str ps_bind_copy_in(ps_bind_str value) {")
    lines.append("    char *copy = ps_str_backing(value.len);")
    lines.append("    if (value.len > 0 && value.data != NULL) {")
    lines.append("        memcpy(copy, value.data, (size_t)value.len);")
    lines.append("    }")
    lines.append("    value.data = copy;")
    lines.append("    return value;")
    lines.append("}")
    lines.append("")
    lines.append("static ps_bind_str ps_bind_copy_out(ps_bind_str value) {")
    lines.append("    char *copy = (char *)malloc(value.len > 0 ? (size_t)value.len : 1);")
    lines.append("    if (copy == NULL) {")
    lines.append("        ps_bind_str empty = {0, NULL, 0, 0};")
    lines.append("        return empty;")
    lines.append("    }")
    lines.append("    if (value.len > 0 && value.data != NULL) {")
    lines.append("        memcpy(copy, value.data, (size_t)value.len);")
    lines.append("    }")
    lines.append("    value.data = copy;")
    lines.append("    return value;")
    lines.append("}")
    lines.append("")
    lines.append("PS_BIND_VIS void *ps_bind_alloc(int64_t len) {")
    lines.append("    if (len < 0) {")
    lines.append("        return NULL;")
    lines.append("    }")
    lines.append("    return malloc(len > 0 ? (size_t)len : 1);")
    lines.append("}")
    lines.append("")
    lines.append("PS_BIND_VIS void ps_bind_free(void *ptr) {")
    lines.append("    free(ptr);")
    lines.append("}")
    lines.append("")
    lines.append("")
    lines.append("/* The module entry, guarded like every exported call: a raise in a")
    lines.append("   module-level statement must reach the importer, not kill the host. */")
    lines.append("extern int32_t pyscriptc_main(void);")
    lines.append("")
    lines.append("static int32_t ps_bind_call_init(void *env) {")
    lines.append("    (void)env;")
    lines.append("    return pyscriptc_main();")
    lines.append("}")
    lines.append("")
    lines.append("PS_BIND_VIS int32_t ps_bind_init(void) {")
    lines.append("    ps_bind_guard(ps_bind_call_init, NULL);")
    lines.append("    return 0;")
    lines.append("}")
    lines.append("")

    for index, fn in enumerate(emitted):
        name = _node_name(fn)
        params = _items(fn, "params")
        rtyp = _opt_record(fn, "returnType")
        ret_kind = _kind_or_none(rtyp) if rtyp is not None else None
        if ret_kind is None:
            ret_kind = "none"
        c_ret = _C_TYPE_MAP[ret_kind]
        target = f"ps_bind_target_{index}"
        struct = f"ps_bind_args_{index}"
        target_ret = "void" if ret_kind in ("str", "bytes") else c_ret
        target_parts: list[str] = []
        if ret_kind in ("str", "bytes"):
            target_parts.append("ps_bind_str *out")
        for param in params:
            pkind = _kind(_type_of(param))
            if pkind in ("str", "bytes"):
                target_parts.extend(("int64_t", "char *", "int64_t", "int32_t"))
            else:
                target_parts.append(_C_TYPE_MAP[pkind])
        target_sig = ", ".join(target_parts) or "void"
        call_items: list[str] = []
        if ret_kind in ("str", "bytes"):
            call_items.append("&raw")
        for i, param in enumerate(params):
            if _kind(_type_of(param)) in ("str", "bytes"):
                call_items.extend(
                    (
                        f"args->p{i}.len",
                        f"args->p{i}.data",
                        f"args->p{i}.nchars",
                        f"args->p{i}.flags",
                    )
                )
            else:
                call_items.append(f"args->p{i}")
        call_args = ", ".join(call_items)

        # The target comes in as a pointer the loader resolved with dlsym on
        # the library itself, not as a call to a symbol: a compiled function
        # named `read` or `write` would otherwise be interposed by the libc
        # symbol already in the process' global scope.
        lines.append(f"/* {name} */")
        lines.append(f"typedef {target_ret} (*{target})({target_sig});")
        lines.append("")
        lines.append("typedef struct {")
        lines.append(f"    {target} target;")
        for i, param in enumerate(params):
            lines.append(f"    {_C_TYPE_MAP[_kind(_type_of(param))]} p{i};")
        if ret_kind != "none":
            lines.append(f"    {c_ret} result;")
        lines.append(f"}} {struct};")
        lines.append("")
        lines.append(f"static int32_t ps_bind_call_{index}(void *env) {{")
        lines.append(f"    {struct} *args = ({struct} *)env;")
        if ret_kind != "none":
            if ret_kind in ("str", "bytes"):
                lines.append("    ps_bind_str raw = {0, NULL, 0, 0};")
                lines.append(f"    args->target({call_args});")
                lines.append("    args->result = ps_bind_copy_out(raw);")
                lines.append("    ps_str_release(raw.data);")
            else:
                lines.append(f"    args->result = args->target({call_args});")
        else:
            lines.append(f"    args->target({call_args});")
        lines.append("    return 0;")
        lines.append("}")
        lines.append("")
        wrapper = shim_symbol(name)
        c_sig_params = ", ".join(
            [f"{target} target", *(f"{_C_TYPE_MAP[_kind(_type_of(p))]} p{i}" for i, p in enumerate(params))]
        )
        lines.append(f"{c_ret} {wrapper}({c_sig_params}) {{")
        lines.append(f"    {struct} args;")
        lines.append("    args.target = target;")
        for i, param in enumerate(params):
            lines.append(f"    args.p{i} = p{i};")
            if _kind(_type_of(param)) in ("str", "bytes"):
                lines.append(f"    args.p{i} = ps_bind_copy_in(args.p{i});")
        if ret_kind != "none":
            lines.append(f"    args.result = {_C_ZERO_MAP[ret_kind]};")
            lines.append(f"    if (ps_bind_guard(ps_bind_call_{index}, &args) != 0) {{")
            lines.append(f"        return {_C_ZERO_MAP[ret_kind]};")
            lines.append("    }")
            lines.append("    return args.result;")
        else:
            lines.append(f"    ps_bind_guard(ps_bind_call_{index}, &args);")
        lines.append("}")
        lines.append("")

    for index, fn in enumerate(emitted):
        name = _node_name(fn)
        params = _items(fn, "params")
        rtyp = _opt_record(fn, "returnType")
        ret_kind = _kind_or_none(rtyp) if rtyp is not None else None
        if ret_kind is None:
            ret_kind = "none"
        c_ret = _C_TYPE_MAP[ret_kind]
        target = f"ps_bind_target_{index}"
        target_ret = "void" if ret_kind in ("str", "bytes") else c_ret
        target_parts: list[str] = []
        if ret_kind in ("str", "bytes"):
            target_parts.append("ps_bind_str *out")
        for param in params:
            pkind = _kind(_type_of(param))
            if pkind in ("str", "bytes"):
                target_parts.extend(("int64_t", "char *", "int64_t", "int32_t"))
            else:
                target_parts.append(_C_TYPE_MAP[pkind])
        target_sig = ", ".join(target_parts) or "void"
        c_params = ", ".join(f"{_C_TYPE_MAP[_kind(_type_of(p))]} p{i}" for i, p in enumerate(params)) or "void"
        args = ", ".join(f"p{i}" for i, _ in enumerate(params))
        call_args = f"({target}){target_symbol(name)}"
        if args:
            call_args += ", " + args
        lines.append(f"extern {target_ret} {target_symbol(name)}({target_sig});")
        lines.append(f"PS_BIND_VIS {c_ret} {export_symbol(name)}({c_params}) {{")
        if ret_kind == "none":
            lines.append(f"    {shim_symbol(name)}({call_args});")
        else:
            lines.append(f"    return {shim_symbol(name)}({call_args});")
        lines.append("}")
        lines.append("")

    return "\n".join(lines)


def render_export_prototypes(emitted: list[dict[str, Any]]) -> list[str]:
    """The C prototypes of the exported functions, one line each.

    Shared by the binding header and the libpyscriptc archive header
    (#2368): one prototype shape, one ownership contract, two consumers.
    """
    lines: list[str] = []
    for fn in emitted:
        name = _node_name(fn)
        params = _items(fn, "params")
        rtyp = _opt_record(fn, "returnType")
        ret_kind = _kind_or_none(rtyp) if rtyp is not None else None
        if ret_kind is None:
            ret_kind = "none"
        c_ret = _C_TYPE_MAP[ret_kind]
        c_params = ", ".join(f"{_C_TYPE_MAP[_kind(_type_of(p))]} p{i}" for i, p in enumerate(params)) or "void"
        lines.append(f"{c_ret} {export_symbol(name)}({c_params});")
    return lines


def render_binding_header(module_name: str, emitted: list[dict[str, Any]]) -> str:
    """Generate the public C header consumed by foreign-language bindings."""
    guard = f"PYSCRIPT_{_safe_symbol(module_name).upper()}_BINDING_H"
    lines = [
        "/* Generated by pyscriptc compile --emit binding. */",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        "#include <stdbool.h>",
        "#include <stdint.h>",
        "",
        "typedef struct {",
        "    int64_t len;",
        "    char *data;",
        "    int64_t nchars;",
        "    int32_t flags;",
        "} ps_bind_str;",
        "",
        "int32_t ps_bind_init(void);",
        "const char *ps_bind_name(void);",
        "const char *ps_bind_message(void);",
        "void ps_bind_clear(void);",
        "void *ps_bind_alloc(int64_t len);",
        "void ps_bind_free(void *ptr);",
        "",
    ]
    lines.extend(render_export_prototypes(emitted))
    lines.extend(["", f"#endif /* {guard} */", ""])
    return "\n".join(lines)


def render_binding_modulemap(module_name: str) -> str:
    """Generate a Clang module map for Swift and other Clang importers."""
    header = f"{module_name}_binding.h"
    return "\n".join(
        [
            f"module {module_name}Binding {{",
            f'    header "{header}"',
            "    export *",
            "}",
            "",
        ]
    )


def render_binding_module(
    module_name: str,
    shlib_filename: str,
    emitted: list[dict[str, Any]],
    skipped: list[tuple[str, str]],
) -> str:
    """Generate the Python loader module text."""
    lines: list[str] = []

    # Module docstring
    lines.append(f'"""Bindings for {module_name}.')
    lines.append("")
    lines.append("An exception raised inside a compiled function is re-raised in the")
    lines.append("caller as the Python class of the same name (`ZeroDivisionError`,")
    lines.append("`ValueError`, ...), or as `CompiledError` with `compiled_class` naming")
    lines.append("the compiled class when it has no builtin counterpart.")
    if skipped:
        lines.append("")
        lines.append("Skipped:")
        for name, reason in skipped:
            lines.append(f"- {name}: {reason}")
    lines.append('"""')

    lines.append("")
    lines.append("from __future__ import annotations")
    lines.append("")
    lines.append("import builtins")
    lines.append("import ctypes")
    lines.append("import sys")
    lines.append("from pathlib import Path")
    lines.append("")
    lines.append("")
    lines.append("class CompiledError(RuntimeError):")
    lines.append('    """Raised when a compiled function encounters an error."""')
    lines.append("")
    lines.append("")
    lines.append("_LIB_DIR = Path(__file__).resolve().parent")
    lines.append('if sys.platform == "darwin":')
    lines.append("    _LIB_CANDIDATES = [")
    lines.append(f"        {repr(shlib_filename)},")
    lines.append(f'        "lib{module_name}.dylib",')
    lines.append(f'        "{module_name}.dylib",')
    lines.append(f'        "lib{module_name}.so",')
    lines.append(f'        "{module_name}.so",')
    lines.append("    ]")
    lines.append('elif sys.platform == "win32":')
    lines.append("    _LIB_CANDIDATES = [")
    lines.append(f"        {repr(shlib_filename)},")
    lines.append(f'        "{module_name}.dll",')
    lines.append(f'        "lib{module_name}.dll",')
    lines.append("    ]")
    lines.append("else:")
    lines.append("    _LIB_CANDIDATES = [")
    lines.append(f"        {repr(shlib_filename)},")
    lines.append(f'        "lib{module_name}.so",')
    lines.append(f'        "{module_name}.so",')
    lines.append(f'        "lib{module_name}.dylib",')
    lines.append(f'        "{module_name}.dylib",')
    lines.append("    ]")
    lines.append("")
    lines.append("_LIB_PATH = None")
    lines.append("for _cand in _LIB_CANDIDATES:")
    lines.append("    _p = _LIB_DIR / _cand")
    lines.append("    if _p.is_file():")
    lines.append("        _LIB_PATH = _p")
    lines.append("        break")
    lines.append("")
    lines.append("if _LIB_PATH is None:")
    lines.append("    _LIB_PATH = _LIB_DIR / _LIB_CANDIDATES[0]")
    lines.append("")
    lines.append("_lib = ctypes.CDLL(str(_LIB_PATH))")
    lines.append("")
    lines.append("")
    lines.append("class _PsStr(ctypes.Structure):")
    lines.append('    """ABI v1 buffer carrier matching the compiled `%ps.str` aggregate."""')
    lines.append("")
    lines.append("    _fields_ = [")
    lines.append('        ("len", ctypes.c_int64),')
    lines.append('        ("data", ctypes.c_void_p),')
    lines.append('        ("nchars", ctypes.c_int64),')
    lines.append('        ("flags", ctypes.c_int32),')
    lines.append("    ]")
    lines.append("")
    lines.append("")
    lines.append("# The exception guard the shim parks a raise in; see CompiledError.")
    lines.append("_bind_pending = _lib.ps_bind_pending")
    lines.append("_bind_pending.argtypes = []")
    lines.append("_bind_pending.restype = ctypes.c_int32")
    lines.append("_bind_name = _lib.ps_bind_name")
    lines.append("_bind_name.argtypes = []")
    lines.append("_bind_name.restype = ctypes.c_char_p")
    lines.append("_bind_message = _lib.ps_bind_message")
    lines.append("_bind_message.argtypes = []")
    lines.append("_bind_message.restype = ctypes.c_char_p")
    lines.append("_bind_clear = _lib.ps_bind_clear")
    lines.append("_bind_clear.argtypes = []")
    lines.append("_bind_clear.restype = None")
    lines.append("_bind_free = _lib.ps_bind_free")
    lines.append("_bind_free.argtypes = [ctypes.c_void_p]")
    lines.append("_bind_free.restype = None")
    lines.append("")
    lines.append("")
    lines.append("def _raise_compiled_error() -> None:")
    lines.append('    """Raise the exception the last compiled call parked at the C ABI."""')
    lines.append('    name = (_bind_name() or b"").decode("utf-8", "replace")')
    lines.append('    message = (_bind_message() or b"").decode("utf-8", "replace")')
    lines.append("    _bind_clear()")
    lines.append("    cls = getattr(builtins, name, None)")
    lines.append("    if isinstance(cls, type) and issubclass(cls, BaseException):")
    lines.append("        raise cls(message) if message else cls()")
    lines.append("    error = CompiledError(message)")
    lines.append("    error.compiled_class = name")
    lines.append("    raise error")
    lines.append("")
    lines.append("")
    lines.append("def _check() -> None:")
    lines.append("    if _bind_pending():")
    lines.append("        _raise_compiled_error()")
    lines.append("")
    lines.append("")
    lines.append("def _pack_buffer(value):")
    lines.append('    """Copy a Python str or bytes value into the ABI v1 carrier."""')
    lines.append("    if isinstance(value, str):")
    lines.append('        data = value.encode("utf-8")')
    lines.append("        nchars = len(value)")
    lines.append("        flags = 1 if len(data) == nchars else 0")
    lines.append("    else:")
    lines.append("        data = bytes(value)")
    lines.append("        nchars = 0")
    lines.append("        flags = 0")
    lines.append("    backing = (")
    lines.append("        ctypes.create_string_buffer(data, len(data)) if data else ctypes.create_string_buffer(1)")
    lines.append("    )")
    lines.append("    return _PsStr(len(data), ctypes.cast(backing, ctypes.c_void_p), nchars, flags), backing")
    lines.append("")
    lines.append("")
    lines.append("def _unpack_buffer(result, as_str: bool):")
    lines.append('    """Copy out and release a caller-owned ABI v1 result buffer."""')
    lines.append("    size = int(result.len or 0)")
    lines.append('    raw = ctypes.string_at(result.data, size) if result.data and size else b""')
    lines.append("    _bind_free(result.data)")
    lines.append('    return raw.decode("utf-8") if as_str else raw')
    lines.append("")
    lines.append("")
    lines.append("# Initialize runtime state and module globals")
    lines.append("_lib.ps_bind_init.argtypes = []")
    lines.append("_lib.ps_bind_init.restype = ctypes.c_int32")
    lines.append("_lib.ps_bind_init()")
    lines.append("_check()")
    lines.append("")

    all_names = ["CompiledError"]

    for fn in emitted:
        name = _node_name(fn)
        target_sym = target_symbol(name)
        params = _items(fn, "params")
        ret_type: dict[str, Any] | None = _opt_record(fn, "returnType")
        resolved_ret_type: dict[str, Any] = ret_type if ret_type is not None else {}
        argtypes = [_CTYPES_TYPE_MAP[_kind(_type_of(p))] for p in params]
        ret_kind = _kind_or_none(resolved_ret_type)
        kind_key: str = "none"
        if ret_kind is not None:
            kind_key = ret_kind
        restype: str = _CTYPES_TYPE_MAP[kind_key]
        # The guarded wrapper takes the resolved function pointer first, so
        # its ctypes shape is the logical one with a leading c_void_p.
        bind_argtypes: list[str] = ["ctypes.c_void_p"]
        for a in argtypes:
            bind_argtypes.append(a)

        sig_parts: list[str] = []
        call_parts: list[str] = []
        for param_index, p in enumerate(params):
            pname = _opt_str(p, "name")
            ptype_str = _PY_TYPE_MAP[_kind(_type_of(p))]
            default = _opt_default(p)
            if default is not None and _maybe_node_kind(default) == "const":
                val_repr = _python_const_repr(_type_of(p), _const_text(default))
                sig_parts.append(f"{pname}: {ptype_str} = {val_repr}")
            else:
                sig_parts.append(f"{pname}: {ptype_str}")
            if _kind(_type_of(p)) in ("str", "bytes"):
                call_parts.append(f"_a{param_index}")
            else:
                call_parts.append(pname)

        ret_annot: str = _PY_TYPE_MAP[kind_key]
        sig_str = ", ".join(sig_parts)
        call_str = ", ".join(call_parts)

        lines.append(f"# {name}")
        lines.append(f"_{name}_impl = getattr(_lib, {repr(target_sym)})")
        lines.append(f"_{name}_impl.argtypes = [{', '.join(argtypes)}]")
        lines.append(f"_{name}_impl.restype = {restype}")
        lines.append(f"_{name}_ptr = ctypes.cast(_{name}_impl, ctypes.c_void_p)")
        lines.append(f"_{name} = getattr(_lib, {repr(shim_symbol(name))})")
        lines.append(f"_{name}.argtypes = [{', '.join(bind_argtypes)}]")
        lines.append(f"_{name}.restype = {restype}")
        lines.append("")
        lines.append("")
        lines.append(f"def {name}({sig_str}) -> {ret_annot}:")
        for param_index, p in enumerate(params):
            if _kind(_type_of(p)) in ("str", "bytes"):
                pname = _opt_str(p, "name")
                lines.append(f"    _a{param_index}, _k{param_index} = _pack_buffer({pname})")
        args = ", ".join([f"_{name}_ptr", call_str]) if call_str else f"_{name}_ptr"
        if ret_kind == "none":
            lines.append(f"    _{name}({args})")
            lines.append("    _check()")
        else:
            lines.append(f"    _result = _{name}({args})")
            lines.append("    _check()")
            if ret_kind in ("str", "bytes"):
                lines.append(f"    return _unpack_buffer(_result, {ret_kind == 'str'})")
            else:
                lines.append("    return _result")
        lines.append("")
        lines.append(f"{name}.argtypes = [{', '.join(argtypes)}]")
        lines.append(f"{name}.restype = {restype}")
        lines.append(f"{name}.raw = _{name}_impl")
        lines.append("")
        all_names.append(name)

    lines.append("__all__ = [")
    for item in all_names:
        lines.append(f"    {repr(item)},")
    lines.append("]")
    lines.append("")

    return "\n".join(lines)
