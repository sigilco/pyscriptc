#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate the index-based AST node store from the vendored Python.asdl (#2366).

The subset's monomorphic storage (a base-typed slot never holds a subclass
value, PS1003) refuses the class-per-node shape CPython's ast uses, and the
runtime's 64 global slots refuse one module-level table per field, so the
generated representation consolidates twice over: a node is an integer id
tagged in KIND with its constructor and rowed in ROW into its per-kind
payload, and the payload tables themselves are rows of a handful of
table-of-tables globals, one per storage class. Sequences of nodes are rows
in a rows table; optional scalars carry presence rows; the ASDL `constant`
type interns into a tagged scalar area (None, bool, int, float, complex,
str, bytes, Ellipsis). The generated module is written in the compilable
subset: the same file runs under python3 for development and compiles
native for deployment.

The dump walker reproduces CPython's `ast.dump` byte-for-byte: constructor
name, `field=value` pairs in ASDL declaration order, sequences as Python
lists, absent optionals and empty sequences omitted, atoms repr'd the way repr prints
them. That is the differential surface the parser proper is validated
against.

    uv run python scripts/gen_parser_nodes.py  # writes src/pyscriptc/parser/nodes.py
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASDL = ROOT / "src/pyscriptc/parser/Python.asdl"
OUT = ROOT / "src/pyscriptc/parser/nodes.py"

BUILTINS = {"identifier", "int", "string", "constant"}


def parse_asdl(text: str) -> list[tuple[str, str, list[tuple[str, str, str]]]]:
    """Parse the ASDL into a constructor list of (sum type, name, fields).

    A field is (type, qualifier, name) with qualifier `*`, `?`, `?*` or
    empty. Product types (`arg = (...)`) yield one constructor named for
    the type itself.
    """
    lines = [raw.split("--")[0].rstrip() for raw in text.splitlines()]
    cleaned = "\n".join(lines)
    body = cleaned[cleaned.index("{") + 1 : cleaned.rindex("}")]
    ctors: list[tuple[str, str, list[tuple[str, str, str]]]] = []
    tname = ""
    for block in re.split(r"\n\s*\n", body):
        block = " ".join(block.split())
        if not block:
            continue
        m = re.match(r"^(\w+)\s*=", block)
        if m:
            tname = m.group(1)
            rest = block[block.index("=") + 1 :]
        elif tname and (block.startswith("|") or re.match(r"^[A-Z(]", block)):
            # a blank line inside a sum type does not end it: the block is
            # more constructors of the type the last `name =` opened.
            rest = block
        else:
            continue
        rest = re.sub(r"\s*attributes\s*\(.*$", "", rest)
        product = rest.strip().startswith("(")
        for part in rest.split("|"):
            part = part.strip()
            if not part:
                continue
            if product:
                pm = re.match(r"^\s*\((.*)\)\s*$", part)
                if pm:
                    ctors.append(
                        (
                            tname,
                            tname,
                            [
                                (fm.group(1), fm.group(2), fm.group(3))
                                for spec in pm.group(1).split(",")
                                if (fm := re.match(r"^(\w+)([?*]{0,2})\s+(\w+)\s*$", spec.strip()))
                            ],
                        )
                    )
                continue
            cm = re.match(r"^([A-Z]\w*)\s*(?:\((.*)\))?$", part)
            if not cm:
                continue
            cname = cm.group(1)
            fields: list[tuple[str, str, str]] = []
            if cm.group(2):
                for spec in cm.group(2).split(","):
                    fm = re.match(r"^(\w+)([?*]{0,2})\s+(\w+)\s*$", spec.strip())
                    if fm:
                        fields.append((fm.group(1), fm.group(2), fm.group(3)))
            ctors.append((tname, cname, fields))
    return ctors


def classify(ftype: str, qual: str) -> str:
    if qual == "?*":
        # a sequence of optional nodes (kw_defaults): rows carry MISSING
        # for the absent entries, and the dump prints None for them.
        return "optidlist"
    if qual == "*":
        return "scalarlist" if ftype in ("identifier", "string", "int") else "idlist"
    if qual == "?":
        if ftype == "int":
            return "optint"
        return "optscalar" if ftype in ("identifier", "string") else "optid"
    if ftype in ("identifier", "string"):
        return "str"
    if ftype == "int":
        return "int"
    if ftype == "constant":
        return "const"
    return "id"


# the storage class of a table: which table-of-tables global it rows into.
CLASS_HOME = {
    "id": "INT",
    "int": "INT",
    "const": "INT",
    "optid": "INT",
    "optint": "INT",
    "presence": "INT",
    "str": "STR",
    "optscalar": "STR",
    "idlist": "ROWS",
    "optidlist": "ROWS",
    "scalarlist": "STRROWS",
    "float": "FLOAT",
}


def pyparam(ftype: str, qual: str) -> str:
    cls = classify(ftype, qual)
    if cls in ("str", "optscalar"):
        return "str"
    if cls == "scalarlist":
        return "list[str]" if ftype in ("identifier", "string") else "list[int]"
    if cls in ("idlist", "optidlist"):
        return "list[int]"
    return "int"


def main() -> int:
    ctors = parse_asdl(ASDL.read_text())

    # assign every field table a row id inside its storage-class home.
    table_ids: dict[tuple[str, str, str], int] = {}  # (cname, fname, kind) -> id
    counters: dict[str, int] = {"INT": 0, "STR": 0, "ROWS": 0, "STRROWS": 0, "FLOAT": 0}

    def alloc(cname: str, fname: str, cls: str) -> int:
        home = CLASS_HOME[cls]
        key = (cname, fname, cls)
        if key in table_ids:
            return table_ids[key]
        tid = counters[home]
        counters[home] += 1
        table_ids[key] = tid
        return tid

    # the constant area takes the first rows of INT (tag+int), FLOAT
    # (real+imag) and STR (payload).
    const_tag = alloc("CONST", "TAG", "int")
    const_int = alloc("CONST", "INT", "int")
    const_float = alloc("CONST", "FLOAT", "float")
    const_imag = alloc("CONST", "IMAG", "float")
    const_str = alloc("CONST", "STR", "str")
    assert const_tag == 0 and const_int == 1 and const_float == 0 and const_imag == 1 and const_str == 0

    field_meta: list[tuple[str, str, str, str, int, int]] = []  # cname, fname, cls, table-id, presence-id
    for _t, cname, fields in ctors:
        for ftype, qual, fname in fields:
            cls = classify(ftype, qual)
            tid = alloc(cname, fname, cls)
            pid = -1
            if cls in ("optscalar", "optint"):
                pid = alloc(cname, fname + "_P", "presence")
            field_meta.append((cname, fname, cls, tid, pid))

    lines: list[str] = []
    emit = lines.append
    emit("# SPDX-License-Identifier: Apache-2.0")
    emit('"""The index-based AST node store, generated from Python.asdl (#2366).')
    emit("")
    emit("GENERATED by scripts/gen_parser_nodes.py - never edit by hand.")
    emit("")
    emit("A node is an integer id: KIND tags its constructor and ROW indexes")
    emit("its per-constructor payload, which rows inside the table-of-tables")
    emit("globals (the 64 global slots refuse one table per field). The")
    emit("subset's monomorphic storage refuses the class-per-node shape,")
    emit("which is why this is not a class hierarchy. init_tables() must run")
    emit("once before the first construction. The dump walker reproduces")
    emit("ast.dump byte-for-byte.")
    emit('"""')
    emit("")
    emit("MISSING: int = -1")
    emit("")
    for idx, (_t, cname, _f) in enumerate(ctors):
        emit(f"KIND_{cname.upper()}: int = {idx}")
    emit("")
    emit("KIND: list[int] = []")
    emit("ROW: list[int] = []")
    emit("TABLES_INT: list[list[int]] = []")
    emit("TABLES_STR: list[list[str]] = []")
    emit("TABLES_ROWS: list[list[list[int]]] = []")
    emit("TABLES_STRROWS: list[list[list[str]]] = []")
    emit("TABLES_FLOAT: list[list[float]] = []")
    emit("")
    emit("")
    emit("def init_tables() -> None:")
    emit("    # one row per field table inside each storage-class home; the")
    emit("    # row count is a generation-time constant.")
    emit("    i: int = 0")
    emit(f"    while i < {counters['INT']}:")
    emit("        TABLES_INT.append([])")
    emit("        i += 1")
    emit("    i = 0")
    emit(f"    while i < {counters['STR']}:")
    emit("        TABLES_STR.append([])")
    emit("        i += 1")
    emit("    i = 0")
    emit(f"    while i < {counters['ROWS']}:")
    emit("        TABLES_ROWS.append([])")
    emit("        i += 1")
    emit("    i = 0")
    emit(f"    while i < {counters['STRROWS']}:")
    emit("        TABLES_STRROWS.append([])")
    emit("        i += 1")
    emit("    i = 0")
    emit(f"    while i < {counters['FLOAT']}:")
    emit("        TABLES_FLOAT.append([])")
    emit("        i += 1")
    emit("")
    emit("")

    # constant constructors: ids index the constant area rows.
    def constfn(name: str, tag: int, intv: str, floatv: str, imagv: str, strv: str, params: str) -> None:
        emit(f"def {name}({params}) -> int:" if params else f"def {name}() -> int:")
        emit(f"    TABLES_INT[{const_tag}].append({tag})")
        emit(f"    TABLES_INT[{const_int}].append({intv})")
        emit(f"    TABLES_FLOAT[{const_float}].append({floatv})")
        emit(f"    TABLES_FLOAT[{const_imag}].append({imagv})")
        emit(f"    TABLES_STR[{const_str}].append({strv})")
        emit(f"    return len(TABLES_INT[{const_tag}]) - 1")
        emit("")
        emit("")

    constfn("make_const_none", 0, "0", "0.0", "0.0", '""', "")
    constfn("make_const_bool", 1, "1 if value else 0", "0.0", "0.0", '""', "value: bool")
    constfn("make_const_int", 2, "value", "0.0", "0.0", '""', "value: int")
    constfn("make_const_float", 3, "0", "value", "0.0", '""', "value: float")
    constfn("make_const_complex", 4, "0", "real", "imag", '""', "real: float, imag: float")
    constfn("make_const_str", 5, "0", "0.0", "0.0", "value", "value: str")
    emit("def make_const_bytes(value: str) -> int:")
    emit("    # bytes travel through the str table latin-1-encoded; the tag")
    emit("    # re-renders them as a bytes repr in the dump.")
    emit(f"    TABLES_INT[{const_tag}].append(6)")
    emit(f"    TABLES_INT[{const_int}].append(0)")
    emit(f"    TABLES_FLOAT[{const_float}].append(0.0)")
    emit(f"    TABLES_FLOAT[{const_imag}].append(0.0)")
    emit(f"    TABLES_STR[{const_str}].append(value)")
    emit(f"    return len(TABLES_INT[{const_tag}]) - 1")
    emit("")
    emit("")
    constfn("make_const_ellipsis", 7, "0", "0.0", "0.0", '""', "")

    # node constructors.
    meta_by_ctor: dict[str, list[tuple[str, str, int, int]]] = {}
    for cname, fname, cls, tid, pid in field_meta:
        meta_by_ctor.setdefault(cname, []).append((fname, cls, tid, pid))
    for _t, cname, fields in ctors:
        params = ", ".join(f"{fname}: {pyparam(ftype, qual)}" for ftype, qual, fname in fields)
        if not params:
            emit(f"def make_{cname.lower()}() -> int:")
        elif len(f"def make_{cname.lower()}({params}) -> int:") <= 118:
            emit(f"def make_{cname.lower()}({params}) -> int:")
        else:
            emit(f"def make_{cname.lower()}(")
            for ftype, qual, fname in fields:
                emit(f"    {fname}: {pyparam(ftype, qual)},")
            emit(") -> int:")
        emit(f"    KIND.append(KIND_{cname.upper()})")
        metas = meta_by_ctor.get(cname, [])
        if not metas:
            emit("    ROW.append(0)")
        else:
            first = metas[0]
            home = CLASS_HOME[first[1]]
            emit(f"    ROW.append(len(TABLES_{home}[{first[2]}]))")
            for fname, cls, tid, pid in metas:
                home = CLASS_HOME[cls]
                if cls == "optscalar":
                    emit(f'    TABLES_INT[{pid}].append(1 if {fname} != "" else 0)')
                    emit(f"    TABLES_STR[{tid}].append({fname})")
                elif cls == "optint":
                    emit(f"    TABLES_INT[{pid}].append(1 if {fname} != MISSING else 0)")
                    emit(f"    TABLES_INT[{tid}].append({fname})")
                else:
                    emit(f"    TABLES_{home}[{tid}].append({fname})")
        emit("    return len(KIND) - 1")
        emit("")
        emit("")
    # accessors: a getter per field (uniform, generation-cost only) plus
    # ctx setters so assignment targets can rewrite their context in place.
    RET = {
        "id": "int",
        "int": "int",
        "const": "int",
        "optid": "int",
        "optint": "int",
        "str": "str",
        "optscalar": "str",
        "idlist": "list[int]",
        "optidlist": "list[int]",
        "scalarlist": "list[str]",
    }
    for _t, cname, fields in ctors:
        for ftype, qual, fname in fields:
            cls = classify(ftype, qual)
            tid = table_ids[(cname, fname, cls)]
            home = CLASS_HOME[cls]
            emit(f"def get_{cname.lower()}_{fname}(node: int) -> {RET[cls]}:")
            emit(f"    return TABLES_{home}[{tid}][ROW[node]]")
            emit("")
            emit("")
            if fname == "ctx":
                emit(f"def set_{cname.lower()}_ctx(node: int, ctx: int) -> None:")
                emit(f"    TABLES_INT[{tid}][ROW[node]] = ctx")
                emit("")
                emit("")

    emit("def complex_part_repr(value: float) -> str:")
    emit("    # complex repr drops the trailing .0 of integral parts, unlike")
    emit("    # the float repr: repr(3j) is '3j' where repr(3.0) is '3.0'.")
    emit("    text: str = repr(value)")
    emit('    if text.endswith(".0"):')
    emit("        return text[: len(text) - 2]")
    emit("    return text")
    emit("")
    emit("")
    emit("def reset_tables() -> None:")
    emit("    # a fresh parse starts from empty tables; list.clear does not")
    emit("    # lower on module globals, so the reset rebinds instead.")
    emit("    global KIND, ROW, TABLES_INT, TABLES_STR, TABLES_ROWS, TABLES_STRROWS, TABLES_FLOAT")
    emit("    KIND = []")
    emit("    ROW = []")
    emit("    TABLES_INT = []")
    emit("    TABLES_STR = []")
    emit("    TABLES_ROWS = []")
    emit("    TABLES_STRROWS = []")
    emit("    TABLES_FLOAT = []")
    emit("")
    emit("")
    # const repr
    emit("def const_repr(cid: int) -> str:")
    emit(f"    tag: int = TABLES_INT[{const_tag}][cid]")
    emit("    if tag == 0:")
    emit('        return "None"')
    emit("    if tag == 1:")
    emit(f'        return "True" if TABLES_INT[{const_int}][cid] == 1 else "False"')
    emit("    if tag == 2:")
    emit(f"        return repr(TABLES_INT[{const_int}][cid])")
    emit("    if tag == 3:")
    emit(f"        return repr(TABLES_FLOAT[{const_float}][cid])")
    emit("    if tag == 4:")
    emit(f"        real: float = TABLES_FLOAT[{const_float}][cid]")
    emit(f"        imag: float = TABLES_FLOAT[{const_imag}][cid]")
    emit("        if real == 0.0:")
    emit('            return complex_part_repr(imag) + "j"')
    emit('        return "(" + complex_part_repr(real) + ("+" if imag >= 0.0 else "") + complex_part_repr(imag) + "j)"')
    emit("    if tag == 5:")
    emit(f"        return repr(TABLES_STR[{const_str}][cid])")
    emit("    if tag == 6:")
    emit(f'        return "b" + repr(TABLES_STR[{const_str}][cid])')
    emit('    return "Ellipsis"')
    emit("")
    emit("")
    emit("def dump_idlist(rows: list[int]) -> str:")
    emit('    parts: str = "["')
    emit("    first: bool = True")
    emit("    for child in rows:")
    emit("        if not first:")
    emit('            parts += ", "')
    emit("        if child == MISSING:")
    emit('            parts += "None"')
    emit("        else:")
    emit("            parts += dump(child)")
    emit("        first = False")
    emit('    parts += "]"')
    emit("    return parts")
    emit("")
    emit("")
    emit("def dump_scalarlist(rows: list[str]) -> str:")
    emit('    parts: str = "["')
    emit("    first: bool = True")
    emit("    for child in rows:")
    emit("        if not first:")
    emit('            parts += ", "')
    emit("        parts += repr(child)")
    emit("        first = False")
    emit('    parts += "]"')
    emit("    return parts")
    emit("")
    emit("")
    emit("def dump(node: int) -> str:")
    emit("    kind: int = KIND[node]")
    emit("    row: int = ROW[node]")
    for _t, cname, _fields in ctors:
        emit(f"    if kind == KIND_{cname.upper()}:")
        metas = meta_by_ctor.get(cname, [])
        if not metas:
            emit(f'        return "{cname}()"')
        else:
            emit("        parts: list[str] = []")
            for fname, cls, tid, pid in metas:
                home = CLASS_HOME[cls]
                if cls == "id":
                    emit(f'        parts.append("{fname}=" + dump(TABLES_INT[{tid}][row]))')
                elif cls in ("idlist", "optidlist"):
                    emit(f"        if len(TABLES_ROWS[{tid}][row]) > 0:")
                    emit(f'            parts.append("{fname}=" + dump_idlist(TABLES_ROWS[{tid}][row]))')
                elif cls == "scalarlist":
                    emit(f"        if len(TABLES_STRROWS[{tid}][row]) > 0:")
                    emit(f'            parts.append("{fname}=" + dump_scalarlist(TABLES_STRROWS[{tid}][row]))')
                elif cls == "optid":
                    emit(f"        if TABLES_INT[{tid}][row] != MISSING:")
                    emit(f'            parts.append("{fname}=" + dump(TABLES_INT[{tid}][row]))')
                elif cls == "optscalar":
                    emit(f"        if TABLES_INT[{pid}][row] == 1:")
                    emit(f'            parts.append("{fname}=" + repr(TABLES_STR[{tid}][row]))')
                elif cls == "optint":
                    emit(f"        if TABLES_INT[{pid}][row] == 1:")
                    emit(f'            parts.append("{fname}=" + repr(TABLES_INT[{tid}][row]))')
                elif cls == "const":
                    emit(f'        parts.append("{fname}=" + const_repr(TABLES_INT[{tid}][row]))')
                else:
                    emit(f'        parts.append("{fname}=" + repr(TABLES_{home}[{tid}][row]))')
            emit(f'        return "{cname}(" + ", ".join(parts) + ")"')
    emit('    return "<bad node>"')
    emit("")
    OUT.write_text("\n".join(lines) + "\n")
    print(f"nodes.py written: {len(ctors)} constructors, slots: {counters}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
