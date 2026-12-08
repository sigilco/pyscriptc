"""The emitter's runtime declarations match the C definitions in arity.

wasm32 object files carry function types and indirect calls check them, so
a declare whose parameter count disagrees with the C definition traps at
run time with signature_mismatch (re_scan and script_slice in the wasm
lane, before the re declares were fixed). Native codegen follows the call
site instead, so the same mistake compiles silently there. This test is
the mechanical net: every `declare @ps_*` in the emitter is counted
against the C definition across the runtime sources, and any disagreement
fails.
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
IR_DECLARE = re.compile(r"declare\s+\w+\s+@(ps_\w+)\(([^)]*)\)")


def c_arities() -> dict[str, int]:
    arities: dict[str, int] = {}
    for path in sorted(RUNTIME.glob("*.c")):
        text = path.read_text(encoding="utf-8")
        for match in C_DEF.finditer(text):
            params = [p for p in match.group(2).split(",") if p.strip() and p.strip() != "void"]
            arities.setdefault(match.group(1), len(params))
    return arities


def ir_declares() -> dict[str, int]:
    declares: dict[str, int] = {}
    for path in sorted(EMIT.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in IR_DECLARE.finditer(text):
            params = [p for p in match.group(2).split(",") if p.strip()]
            declares.setdefault(match.group(1), len(params))
    return declares


def test_ir_declares_match_c_arity() -> None:
    c = c_arities()
    declares = ir_declares()
    assert len(declares) > 50, f"the audit should see most of the runtime surface, found {len(declares)}"
    mismatches = []
    for name, arity in sorted(declares.items()):
        if name in c and c[name] != arity:
            mismatches.append(f"{name}: the IR declare has {arity} parameters, the C definition {c[name]}")
    assert not mismatches, "; ".join(mismatches)
