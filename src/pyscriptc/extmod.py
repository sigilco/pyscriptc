# SPDX-License-Identifier: Apache-2.0
"""The CPython extension-module output mode (`pyscriptc compile --emit ext`).

Where `--emit binding` ships a shared library plus a ctypes loader, `--emit
ext` ships one artifact: a CPython extension module (`<name>.abi3.so`) that
unmodified CPython imports directly. The exported surface is the same typed
subset the binding analysis names (int, float, bool, str, bytes parameters
and returns, plus None returns), but every call crosses as a real C API
`PyCFunction`: no ctypes marshaling, keyword-less positional calls, and a
raise inside compiled code comes back as the Python exception of the same
class, not a process exit.

The glue is a generated C unit compiled against the limited API
(`Py_LIMITED_API` at the 3.11 floor), so the module imports on CPython 3.11
and every later minor without a rebuild. On Linux and macOS
the Python symbols stay undefined at link time and resolve from the host
interpreter at import; macOS links with `-undefined dynamic_lookup`.

The ABI inside the library is the binding one: the generated LLVM shim
(`render_binding_llvm_shim`) hands every exported function a stable scalar
signature, and the C glue runs each call under `ps_bind_guard` so a raise
unwinds to the setjmp frame at the ABI edge and is re-raised in the caller.
"""

from __future__ import annotations

import sys
import sysconfig
from pathlib import Path
from typing import Any

from pyscriptc.binding import analyze_binding, render_binding_llvm_shim, target_symbol  # noqa: F401  (re-exported seam)
from pyscriptc.emit._ir import (
    _const_text,
    _items,
    _kind,
    _kind_or_none,
    _node_name,
    _opt_default,
    _opt_record,
    _opt_str,
    _type_of,
)
from pyscriptc.errors import IRError
from pyscriptc.tacc import tget

# The limited-API floor: the oldest supported CPython minor. A module built
# against it imports on 3.11 and every later CPython without a rebuild - the
# compiled artifact's semantics are frozen into its own runtime, so the host
# minor only gates the ABI, never the behavior.
LIMITED_API_HEX = "0x030B0000"

_SCALAR_C = {"int": "int64_t", "float": "double", "bool": "bool"}

# PyArg_ParseTuple format units for the scalar kinds. str and bytes parse as
# "O" and check the exact type by hand so a non-str object is a TypeError
# naming the parameter, never a silent truthiness or buffer-protocol read.
_PARSE_UNIT = {"int": "L", "float": "d", "bool": "p"}


def ext_module_filename(stem: str) -> str:
    """The importable artifact name: the abi3 suffix of the host platform."""
    if sys.platform == "win32":
        return f"{stem}.abi3.pyd"
    return f"{stem}.abi3.so"


def python_include_dir() -> Path:
    """The CPython headers the glue compiles against.

    The running interpreter is the pinned CPython (the compiler requires it),
    so its own include tree is the right one and no runtime-pack download is
    needed. `PYSC_PYTHON_INCLUDE` overrides for cross-shaped builds.
    """
    import os

    override = tget(os.environ, "PYSC_PYTHON_INCLUDE", "").strip()
    if override:
        directory = Path(override)
    else:
        directory = Path(sysconfig.get_path("include"))
    if not (directory / "Python.h").is_file():
        raise IRError(
            f"no CPython headers at {directory} (Python.h is missing); "
            "point PYSC_PYTHON_INCLUDE at the include directory of a CPython 3.14+ install"
        )
    return directory


def check_ext_module_name(stem: str) -> None:
    """Refuse a module name the C ABI cannot spell.

    `PyInit_<name>` must be the module name encoded as a plain C identifier;
    CPython's own non-ASCII encoding (PEP 489 punycode) is out of scope for
    the first cut, so the error names the constraint instead of emitting a
    module the importer cannot find.
    """
    if not stem.isascii() or not stem.isidentifier():
        raise IRError(
            f"extension module name {stem!r} is not an ascii identifier; "
            "rename the source file (the PyInit symbol must spell the module name)"
        )


def _c_string_literal(text: str) -> str:
    """A C string literal for an ascii identifier or message fragment."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _c_bytes_literal(data: bytes) -> str:
    """A C string literal with every byte hex-escaped.

    Uniform escaping keeps the variable-length hex escapes unambiguous: a
    literal ASCII character after a `\\xNN` escape would otherwise merge
    into it. Empty data still needs a valid literal (the empty string).
    """
    if not data:
        return '""'
    return '"' + "".join(f"\\x{byte:02x}" for byte in data) + '"'


def _default_const(param: dict[str, Any]) -> str | None:
    """The constant text of a parameter default, or None when it has none."""
    default = _opt_default(param)
    if default is None:
        return None
    return _const_text(default)


def _bool_const(text: object) -> bool:
    if isinstance(text, bool):
        return text
    return str(text).strip().lower() in ("true", "1")


def render_ext_glue(module_name: str, emitted: list[dict[str, Any]]) -> str:
    """Generate the C extension glue for the emitted functions.

    Every exported function becomes a `PyCFunction` that parses positional
    arguments, copies str/bytes inputs into runtime-owned memory, runs the
    scalar-ABI target under `ps_bind_guard` and converts the result. A raise
    inside compiled code comes back through the guard's parked record as the
    Python exception of the same class.
    """
    lines: list[str] = []
    lines.append("/* The CPython extension glue for a pyscriptc compiled module.")
    lines.append("")
    lines.append(f"   Generated by `pyscriptc compile --emit ext` for {module_name}.")
    lines.append("   Each exported function is a PyCFunction: arguments parse with the")
    lines.append("   limited C API, the call runs under the runtime's setjmp guard at the")
    lines.append("   ABI edge, and a raise is re-raised as the Python class of the same")
    lines.append("   name (CompiledError when it has no builtin counterpart). Built")
    lines.append(f"   against Py_LIMITED_API {LIMITED_API_HEX}, so the module imports on")
    lines.append("   CPython 3.11 and every later minor. */")
    lines.append("")
    lines.append(f"#define Py_LIMITED_API {LIMITED_API_HEX}")
    lines.append("#include <Python.h>")
    lines.append("")
    lines.append("#include <stdbool.h>")
    lines.append("#include <stddef.h>")
    lines.append("#include <stdint.h>")
    lines.append("#include <stdlib.h>")
    lines.append("#include <string.h>")
    lines.append("")
    lines.append('#include "ps_rt.h"')
    lines.append("")
    lines.append("/* The ABI v1 buffer carrier, matching the emitted `%ps.str` aggregate. */")
    lines.append("typedef struct {")
    lines.append("    int64_t len;")
    lines.append("    char *data;")
    lines.append("    int64_t nchars;")
    lines.append("    int32_t flags;")
    lines.append("} ps_bind_str;")
    lines.append("")
    lines.append("extern int32_t pyscriptc_main(void);")
    lines.append("extern char *ps_str_backing(int64_t n);")
    lines.append("int pyscriptc_init(void);")
    lines.append("")
    lines.append("static PyObject *ext_compiled_error = NULL;")
    lines.append("")
    lines.append("/* Re-raise the exception the guard parked, as the Python class of the")
    lines.append("   same name. A user exception class has no builtin counterpart, so it")
    lines.append("   becomes CompiledError carrying `compiled_class`, mirroring the ctypes")
    lines.append("   loader. */")
    lines.append("static PyObject *ext_raise_parked(void) {")
    lines.append("    const char *name = ps_bind_name();")
    lines.append("    const char *message = ps_bind_message();")
    lines.append("    PyObject *builtins = PyEval_GetBuiltins();")
    lines.append("    PyObject *cls = NULL;")
    lines.append("    if (name != NULL && builtins != NULL) {")
    lines.append("        cls = PyDict_GetItemString(builtins, name);")
    lines.append("    }")
    lines.append("    if (cls != NULL && PyType_Check(cls) &&")
    lines.append("        PyType_IsSubtype((PyTypeObject *)cls, (PyTypeObject *)PyExc_BaseException)) {")
    lines.append('        PyErr_SetString(cls, message != NULL ? message : "");')
    lines.append("    } else {")
    lines.append('        PyObject *full = PyUnicode_FromFormat("%s%s%s",')
    lines.append('            name != NULL ? name : "CompiledError",')
    lines.append('            message != NULL && message[0] != \'\\0\' ? ": " : "",')
    lines.append('            message != NULL ? message : "");')
    lines.append("        if (full != NULL) {")
    lines.append(
        "            PyErr_SetObject(ext_compiled_error != NULL ? ext_compiled_error : PyExc_RuntimeError, full);"
    )
    lines.append("            Py_DECREF(full);")
    lines.append("        }")
    lines.append("    }")
    lines.append("    ps_bind_clear();")
    lines.append("    return NULL;")
    lines.append("}")
    lines.append("")
    lines.append("/* Copy a UTF-8 buffer into runtime-owned memory: the compiled runtime")
    lines.append("   may retain a value past the call, so the interpreter-owned buffer can")
    lines.append("   never be handed over directly. */")
    lines.append("static char *ext_copy_in(const char *data, int64_t len) {")
    lines.append("    char *copy = ps_str_backing(len > 0 ? len : 1);")
    lines.append("    if (copy == NULL) {")
    lines.append("        return NULL;")
    lines.append("    }")
    lines.append("    if (len > 0 && data != NULL) {")
    lines.append("        memcpy(copy, data, (size_t)len);")
    lines.append("    }")
    lines.append("    ps_own(copy);")
    lines.append("    return copy;")
    lines.append("}")
    lines.append("")
    lines.append("static int32_t ext_call_init(void *env) {")
    lines.append("    (void)env;")
    lines.append("    return pyscriptc_main();")
    lines.append("}")
    lines.append("")

    for fn in emitted:
        name = _node_name(fn)
        params = _items(fn, "params")
        rtyp = _opt_record(fn, "returnType")
        ret_kind = _kind_or_none(rtyp) if rtyp is not None else "none"
        if ret_kind is None:
            ret_kind = "none"
        sym = target_symbol(name)

        # The extern declaration of the scalar-ABI target, spelled in C.
        target_parts: list[str] = []
        if ret_kind in ("str", "bytes"):
            target_parts.append("ps_bind_str *out")
        for param in params:
            pkind = _kind(_type_of(param))
            if pkind in ("str", "bytes"):
                target_parts.extend(("int64_t", "char *", "int64_t", "int32_t"))
            else:
                target_parts.append(_SCALAR_C[pkind])
        target_sig = ", ".join(target_parts) or "void"
        target_ret = "void" if ret_kind in ("str", "bytes") else _SCALAR_C.get(ret_kind, "void")
        lines.append(f"extern {target_ret} {sym}({target_sig});")

        struct = f"ext_args_{name}"
        lines.append("typedef struct {")
        for i, param in enumerate(params):
            lines.append(f"    {_SCALAR_C.get(_kind(_type_of(param)), 'ps_bind_str')} p{i};")
        if ret_kind != "none":
            lines.append(f"    {_SCALAR_C.get(ret_kind, 'ps_bind_str')} result;")
        lines.append(f"}} {struct};")
        lines.append("")
        lines.append(f"static int32_t ext_call_{name}(void *env) {{")
        lines.append(f"    {struct} *a = ({struct} *)env;")
        call_items: list[str] = []
        if ret_kind in ("str", "bytes"):
            call_items.append("&a->result")
        for i, param in enumerate(params):
            if _kind(_type_of(param)) in ("str", "bytes"):
                call_items.extend((f"a->p{i}.len", f"a->p{i}.data", f"a->p{i}.nchars", f"a->p{i}.flags"))
            else:
                call_items.append(f"a->p{i}")
        call_args = ", ".join(call_items)
        if ret_kind == "none":
            lines.append(f"    {sym}({call_args});")
        elif ret_kind in ("str", "bytes"):
            lines.append(f"    {sym}({call_args});")
        else:
            lines.append(f"    a->result = {sym}({call_args});")
        lines.append("    return 0;")
        lines.append("}")
        lines.append("")

        # The PyCFunction wrapper.
        lines.append(f"static PyObject *ext_py_{name}(PyObject *self, PyObject *args) {{")
        lines.append("    (void)self;")
        units = [_PARSE_UNIT.get(_kind(_type_of(p)), "O") for p in params]
        for opt_index, p in enumerate(params):
            if _default_const(p) is not None:
                units.insert(opt_index, "|")
                break
        fmt = "".join(units)
        parse_targets: list[str] = []
        lines.append(f"    {struct} a;")
        lines.append("    memset(&a, 0, sizeof(a));")
        for i, param in enumerate(params):
            pkind = _kind(_type_of(param))
            pname = _opt_str(param, "name")
            seed = _default_const(param)
            if pkind == "int":
                lines.append(f"    long long s{i} = {seed if seed is not None else '0'};")
                parse_targets.append(f"&s{i}")
            elif pkind == "float":
                lines.append(f"    double s{i} = {seed if seed is not None else '0.0'};")
                parse_targets.append(f"&s{i}")
            elif pkind == "bool":
                truthy = "1" if seed is not None and _bool_const(seed) else "0"
                lines.append(f"    int s{i} = {truthy};")
                parse_targets.append(f"&s{i}")
            else:
                lines.append(f"    PyObject *s{i} = NULL;")
                parse_targets.append(f"&s{i}")
        units = _c_string_literal(fmt + ":" + name)
        targets = (", " + ", ".join(parse_targets)) if parse_targets else ""
        lines.append(f"    if (!PyArg_ParseTuple(args, {units}{targets})) {{")
        lines.append("        return NULL;")
        lines.append("    }")
        for i, param in enumerate(params):
            pkind = _kind(_type_of(param))
            pname = _opt_str(param, "name")
            if pkind == "int":
                lines.append(f"    a.p{i} = (int64_t)s{i};")
            elif pkind == "float":
                lines.append(f"    a.p{i} = s{i};")
            elif pkind == "bool":
                lines.append(f"    a.p{i} = s{i} ? true : false;")
            elif pkind == "str":
                seed_str = _default_const(param)
                if seed_str is not None:
                    encoded = seed_str.encode("utf-8")
                    lines.append(f"    if (s{i} == NULL) {{")
                    lines.append(f"        static const char def{i}[] = {_c_bytes_literal(encoded)};")
                    lines.append(f"        int64_t dlen = {len(encoded)};")
                    lines.append(f"        char *copy = ext_copy_in(def{i}, dlen);")
                    lines.append("        if (copy == NULL) {")
                    lines.append("            return PyErr_NoMemory();")
                    lines.append("        }")
                    lines.append("        int64_t nchars = 0;")
                    lines.append("        int32_t flags = 0;")
                    lines.append("        ps_str_counts(dlen, copy, &nchars, &flags);")
                    lines.append(f"        a.p{i}.len = dlen;")
                    lines.append(f"        a.p{i}.data = copy;")
                    lines.append(f"        a.p{i}.nchars = nchars;")
                    lines.append(f"        a.p{i}.flags = flags;")
                    lines.append(f"        goto done{i};")
                    lines.append("    }")
                lines.append(f"    if (!PyUnicode_Check(s{i})) {{")
                lines.append(
                    f"        PyErr_Format(PyExc_TypeError, \"{name}() argument '{pname}' must be str, not %T\", s{i});"
                )
                lines.append("        return NULL;")
                lines.append("    }")
                lines.append("    {")
                lines.append("        Py_ssize_t ulen = 0;")
                lines.append(f"        const char *udata = PyUnicode_AsUTF8AndSize(s{i}, &ulen);")
                lines.append("        if (udata == NULL) {")
                lines.append("            return NULL;")
                lines.append("        }")
                lines.append("        char *copy = ext_copy_in(udata, (int64_t)ulen);")
                lines.append("        if (copy == NULL) {")
                lines.append("            return PyErr_NoMemory();")
                lines.append("        }")
                lines.append("        int64_t nchars = 0;")
                lines.append("        int32_t flags = 0;")
                lines.append("        ps_str_counts((int64_t)ulen, copy, &nchars, &flags);")
                lines.append(f"        a.p{i}.len = (int64_t)ulen;")
                lines.append(f"        a.p{i}.data = copy;")
                lines.append(f"        a.p{i}.nchars = nchars;")
                lines.append(f"        a.p{i}.flags = flags;")
                lines.append("    }")
                if seed_str is not None:
                    lines.append(f"    done{i}:;")
            else:  # bytes
                seed_bytes = _default_const(param)
                if seed_bytes is not None:
                    encoded_bytes = seed_bytes.encode("latin-1")
                    lines.append(f"    if (s{i} == NULL) {{")
                    lines.append(f"        static const char def{i}[] = {_c_bytes_literal(encoded_bytes)};")
                    lines.append(f"        int64_t dlen = {len(encoded_bytes)};")
                    lines.append(f"        char *copy = ext_copy_in(def{i}, dlen);")
                    lines.append("        if (copy == NULL) {")
                    lines.append("            return PyErr_NoMemory();")
                    lines.append("        }")
                    lines.append(f"        a.p{i}.len = dlen;")
                    lines.append(f"        a.p{i}.data = copy;")
                    lines.append(f"        a.p{i}.nchars = 0;")
                    lines.append(f"        a.p{i}.flags = 0;")
                    lines.append(f"        goto done{i};")
                    lines.append("    }")
                lines.append(f"    if (!PyBytes_Check(s{i})) {{")
                lines.append(
                    f"        PyErr_Format(PyExc_TypeError, \"{name}() argument '{pname}' must be bytes, not %T\","
                    f"        s{i});"
                )
                lines.append("        return NULL;")
                lines.append("    }")
                lines.append("    {")
                lines.append(f"        int64_t blen = (int64_t)PyBytes_Size(s{i});")
                lines.append(f"        char *copy = ext_copy_in(PyBytes_AsString(s{i}), blen);")
                lines.append("        if (copy == NULL) {")
                lines.append("            return PyErr_NoMemory();")
                lines.append("        }")
                lines.append(f"        a.p{i}.len = blen;")
                lines.append(f"        a.p{i}.data = copy;")
                lines.append(f"        a.p{i}.nchars = 0;")
                lines.append(f"        a.p{i}.flags = 0;")
                lines.append("    }")
                if seed_bytes is not None:
                    lines.append(f"    done{i}:;")
        lines.append(f"    if (ps_bind_guard(ext_call_{name}, &a) != 0) {{")
        lines.append("        return ext_raise_parked();")
        lines.append("    }")
        if ret_kind == "none":
            lines.append("    Py_RETURN_NONE;")
        elif ret_kind == "int":
            lines.append("    return PyLong_FromLongLong((long long)a.result);")
        elif ret_kind == "float":
            lines.append("    return PyFloat_FromDouble(a.result);")
        elif ret_kind == "bool":
            lines.append("    return PyBool_FromLong(a.result ? 1 : 0);")
        elif ret_kind == "str":
            lines.append("    PyObject *out = PyUnicode_FromStringAndSize(")
            lines.append('        a.result.len > 0 ? a.result.data : "", (Py_ssize_t)a.result.len);')
            lines.append("    return out;")
        else:  # bytes
            lines.append("    PyObject *out = PyBytes_FromStringAndSize(")
            lines.append('        a.result.len > 0 ? a.result.data : "", (Py_ssize_t)a.result.len);')
            lines.append("    return out;")
        lines.append("}")
        lines.append("")

    lines.append("static PyMethodDef ext_methods[] = {")
    for fn in emitted:
        name = _node_name(fn)
        lines.append(f"    {{{_c_string_literal(name)}, ext_py_{name}, METH_VARARGS, NULL}},")
    lines.append("    {NULL, NULL, 0, NULL}")
    lines.append("};")
    lines.append("")
    lines.append("static struct PyModuleDef ext_module_def = {")
    lines.append("    PyModuleDef_HEAD_INIT,")
    lines.append(f"    {_c_string_literal(module_name)},")
    lines.append("    NULL,")
    lines.append("    -1,")
    lines.append("    ext_methods,")
    lines.append("};")
    lines.append("")
    lines.append(f"PyMODINIT_FUNC PyInit_{module_name}(void) {{")
    lines.append("    ext_compiled_error = PyErr_NewException(")
    lines.append(f"        {_c_string_literal(module_name + '.CompiledError')}, PyExc_RuntimeError, NULL);")
    lines.append("    if (ext_compiled_error == NULL) {")
    lines.append("        return NULL;")
    lines.append("    }")
    lines.append("    pyscriptc_init();")
    lines.append("    if (ps_bind_guard(ext_call_init, NULL) != 0) {")
    lines.append("        ext_raise_parked();")
    lines.append("        return NULL;")
    lines.append("    }")
    lines.append("    PyObject *module = PyModule_Create(&ext_module_def);")
    lines.append("    if (module == NULL) {")
    lines.append("        return NULL;")
    lines.append("    }")
    lines.append('    if (PyModule_AddObjectRef(module, "CompiledError", ext_compiled_error) < 0) {')
    lines.append("        Py_DECREF(module);")
    lines.append("        return NULL;")
    lines.append("    }")
    lines.append("    return module;")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)
