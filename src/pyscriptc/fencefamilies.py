# SPDX-License-Identifier: Apache-2.0
"""Fence family classification shared by diagnostics and coverage reporting."""

from __future__ import annotations

import re


def family_of(code: str, message: str) -> str:
    if re.search(r"runtime reflection \(", message) is not None:
        return "reflection"
    if re.search(r"keyword forwarding \(\*\*kwargs\)", message) is not None:
        return "reflection"
    if code == "PS1102":
        return "optional-types"
    if code == "PS1103":
        return "generic-alias"
    if code == "PS1104":
        return "dynamic-annotation"
    if code == "PS1105":
        return "forward-reference"
    if code == "PS1106":
        return "unlowered-type-name"
    if code == "PS1201":
        return "decorators"
    if code == "PS1202":
        return "parameter-forms"
    if code == "PS1203":
        return "class-keywords"
    if code == "PS1204":
        return "class-body"
    if code == "PS1205":
        return "except-as"
    if code == "PS1206":
        return "with-as"
    if code == "PS1001":
        if re.search(r"^parameter .+ needs an annotation$", message) is not None:
            return "param-inference"
        if re.search(r"needs an annotation before use$", message) is not None:
            return "local-inference"
        if re.search(r"needs a return annotation$", message) is not None:
            return "return-inference"
        if re.search(r"needs an initial value$|needs __init__$|does not assign", message) is not None:
            return "uninitialized-field"
        if re.search(r"is not a value type in the IR|is not a lowered type in the IR", message) is not None:
            return "value-type"
        return "annotation-other"
    if code == "PS1003" or code == "PS4204":
        return "type-mismatch"
    if code == "PS1004":
        return "fall-off-end"
    if code == "PS2001":
        if re.search(r"is not a field$|has no fields$", message) is not None:
            return "field-lookup"
        found = re.search(r"is not in the lowered subset of ([\w.]+)", message)
        if found is not None:
            group = found.group(1)
            if group is not None:
                return "stdlib:" + group
        return "construct-other"
    if code == "PS2002":
        if re.search(r"is not exported by this package", message) is not None:
            return "export-cascade"
        if re.search(r"^circular import: ", message) is not None:
            return "import-cycle"
        if re.search(r"^this class .+ is not lowered", message) is not None:
            return "class-cascade"
        if re.search(r"is not in the closed import table", message) is not None:
            return "import-table"
        if re.search(r"is not a local or parameter", message) is not None:
            return "name-resolution"
        if re.search(r"is a typing name and is not a value", message) is not None:
            return "typing-value"
        if re.search(r"^module .+ is not lowered|module .+ is not a value", message) is not None:
            return "module-value"
        if re.search(r"^call to .+ is not lowered|call of attribute is not lowered", message) is not None:
            return "unlowered-call"
        if re.search(r"AsyncFunctionDef|async ", message) is not None:
            return "async"
        if re.search(r"\benum\b", message) is not None:
            return "enum"
        if re.search(r"at module scope is not lowered", message) is not None:
            return "module-statements"
        if re.search(r"module assignment", message) is not None:
            return "module-assign"
        if re.search(r"decorators? ", message) is not None:
            return "decorators"
        if re.search(r"resumable|generator|\byield\b", message) is not None:
            return "generators"
        if re.search(r"contextmanager", message) is not None:
            return "contextmanager"
        return "construct-other"
    if code == "PS2006":
        return "decorators"
    if code == "PS2003":
        if re.search(r"keyword arguments", message) is not None:
            return "keyword-args"
        return "call-arity"
    if code == "PS2004":
        return "operator"
    if code == "PS2005":
        return "non-latin1"
    if code == "PS2101":
        return "queued-stdlib"
    if code == "PS4201" or code == "PS4202":
        return "refused-dynamic-attrs"
    if code == "PS4203":
        return "refused-finalizer"
    return "construct-other"
