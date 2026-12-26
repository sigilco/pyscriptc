"""The emitter's runtime declarations match the runtime definitions.

wasm32 object files carry function types and indirect calls check them, so
a declare whose parameter count or result type disagrees with the runtime
traps at run time with a signature mismatch. Native codegen follows the call
site instead, so the same mistake compiles silently there. This test is the
mechanical net: every literal `declare @ps_*` and `_abi_decl("ps_*")` in the
emitter is counted against the runtime sources and public prototypes, and any
disagreement fails.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "src" / "pyscriptc" / "runtime"
EMIT = ROOT / "src" / "pyscriptc" / "emit" / "llvm"

C_TYPE = r"(?:Ps\w+|void|int64_t|int32_t|uint64_t|uint32_t|int|char|double|bool|size_t|PyObject|signed|unsigned)"
C_DEF = re.compile(
    C_TYPE + r"[\s\*]+(ps_\w+)\s*\(([^;{]*)\)\s*\{",
    re.M,
)
IR_DECLARE = re.compile(r"declare\s+(\w+)\s+@(ps_\w+)\(([^)]*)\)")
ABI_DECL = re.compile(r"_abi_decl\(\s*[\"'](ps_\w+)[\"']\s*,\s*[\"'](\w+)[\"']\s*,\s*\[([^\]]*)\]")
PROTO = re.compile(
    r"^(?:__attribute__\(\(noreturn\)\)\s+)?"
    r"(?P<ret>(?:const\s+)?(?:Ps\w+|void|int64_t|int32_t|uint64_t|uint32_t|int|char|double|bool|size_t|PyObject)(?:\s*\*)?)"
    r"\s*(?P<name>ps_\w+)\s*\((?P<params>[^;{]*)\)\s*;"
)


def c_arities() -> dict[str, int]:
    arities: dict[str, int] = {}
    for path in sorted(RUNTIME.glob("*.c")):
        text = path.read_text(encoding="utf-8")
        for match in C_DEF.finditer(text):
            params = [p for p in match.group(2).split(",") if p.strip() and p.strip() != "void"]
            arities.setdefault(match.group(1), len(params))
    return arities


def header_prototypes() -> dict[str, tuple[str, int]]:
    prototypes: dict[str, tuple[str, int]] = {}
    text = (RUNTIME / "ps_rt.h").read_text(encoding="utf-8")
    for line in text.splitlines():
        match = PROTO.match(line.strip())
        if match is None:
            continue
        params = [p for p in match.group("params").split(",") if p.strip() and p.strip() != "void"]
        prototypes[match.group("name")] = (match.group("ret"), len(params))
    return prototypes


def ir_declares() -> dict[str, tuple[str, int, str]]:
    declares: dict[str, tuple[str, int, str]] = {}
    for path in sorted(EMIT.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in IR_DECLARE.finditer(text):
            params = [p for p in match.group(3).split(",") if p.strip()]
            declares.setdefault(match.group(2), (match.group(1), len(params), f"{path.name} declare"))
        for match in ABI_DECL.finditer(text):
            params = [p for p in match.group(3).split(",") if p.strip()]
            declares.setdefault(match.group(1), (match.group(2), len(params), f"{path.name} _abi_decl"))
    return declares


def llvm_result(c_type: str) -> str | None:
    ret = " ".join(c_type.replace("const ", "").split())
    if "*" in ret or ret.startswith("Ps") or ret.startswith("PyObject"):
        return "ptr"
    return {
        "void": "void",
        "int64_t": "i64",
        "uint64_t": "i64",
        "int32_t": "i32",
        "uint32_t": "i32",
        "int": "i32",
        "bool": "i32",
        "double": "double",
        "char": "i8",
    }.get(ret)


def test_ir_declares_match_c_arity() -> None:
    c = c_arities()
    declares = ir_declares()
    assert len(declares) > 50, f"the audit should see most of the runtime surface, found {len(declares)}"
    mismatches = []
    for name, (_ret, arity, origin) in sorted(declares.items()):
        if name in c and c[name] != arity:
            mismatches.append(f"{name}: the IR {origin} has {arity} parameters, the C definition {c[name]}")
    assert not mismatches, "; ".join(mismatches)


def test_ir_declares_match_public_result_types_and_arity() -> None:
    """The public prototype is the ABI contract, including the Zig runtime units."""
    prototypes = header_prototypes()
    declares = ir_declares()
    mismatches = []
    for name, (ir_ret, ir_arity, origin) in sorted(declares.items()):
        if name not in prototypes:
            continue
        c_ret, c_arity = prototypes[name]
        expected = llvm_result(c_ret)
        if expected is not None and expected != ir_ret:
            mismatches.append(f"{name}: the IR {origin} returns {ir_ret}, the runtime prototype {c_ret} ({expected})")
        if c_arity != ir_arity:
            mismatches.append(f"{name}: the IR {origin} has {ir_arity} parameters, the runtime prototype {c_arity}")
    assert not mismatches, "; ".join(mismatches)
