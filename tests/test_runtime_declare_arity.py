"""The emitter's runtime declarations match the C definitions in arity and type.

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

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.cli import main
from pyscriptc.errors import IRError
from pyscriptc.llvm import emit_llvm
from pyscriptc.lower import lower_file

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "src" / "pyscriptc" / "runtime"
EMIT = ROOT / "src" / "pyscriptc" / "emit" / "llvm"
WASMTIME = os.environ.get("PYSC_WASMTIME", "wasmtime")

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


# The width check. wasm32 traps on a result or parameter type that differs
# from the definition, not only on a missing parameter, so each declare is
# compared with the prototype in the runtime headers.
PROTOTYPE = re.compile(r"^\s*(?:const\s+)?(\w+)\s*(\**)\s*(ps_\w+)\s*\(([^;{]*?)\)\s*;", re.M | re.S)
IR_DECLARE_TYPES = re.compile(r"^declare (?:\w+ )*?(\w+) @(ps_\w+)\(([^)]*)\)", re.M)
IR_TYPE = {
    "int64_t": "i64",
    "uint64_t": "i64",
    "int32_t": "i32",
    "uint32_t": "i32",
    "int": "i32",
    "double": "double",
    "void": "void",
}
PROBES = sorted((ROOT / "probes" / "differential").glob("*.py"))
PREDICATES = """\
def main() -> None:
    s: str = "Ab1"
    b: bytes = b"Ab1"
    print(s.isdigit(), s.isalpha(), s.isalnum(), s.isspace(), s.isupper(), s.islower())
    print(s.isdecimal(), s.isnumeric(), s.isprintable(), s.istitle(), s.isidentifier(), s.isascii())
    print(b.isdigit(), b.isalpha(), b.isalnum(), b.isspace(), b.isupper(), b.islower())
    print((3).is_integer(), (2.5).is_integer(), "é".isascii(), " ".isspace())


main()
"""

TASK_BOOLS = """\
import asyncio


async def child() -> int:
    return 1


async def main() -> None:
    task: asyncio.Task[int] = asyncio.create_task(child())
    print("before", task.done())
    await task
    print("after", task.done(), task.cancelled(), task.cancel())


asyncio.run(main())
"""


def _ir_type(param: str) -> str:
    if "*" in param or "[" in param:
        return "ptr"
    word = param.replace("const ", "").split()[0]
    return IR_TYPE.get(word, word)


def c_signatures() -> dict[str, tuple[str, list[str]]]:
    signatures: dict[str, tuple[str, list[str]]] = {}
    for path in sorted(RUNTIME.glob("*.h")):
        text = re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(encoding="utf-8"), flags=re.S)
        for ret, stars, name, params in PROTOTYPE.findall(text):
            if ret in {"return", "else"}:
                continue
            kinds = [_ir_type(p) for p in params.split(",") if p.strip() and p.strip() != "void"]
            signatures[name] = ("ptr" if stars else IR_TYPE.get(ret, ret), kinds)
    return signatures


SIGNATURES = c_signatures()


def _type_mismatches(ir: str) -> list[str]:
    out: list[str] = []
    for ret, name, params in IR_DECLARE_TYPES.findall(ir):
        have = (ret, [p.split()[0] for p in params.split(",") if p.strip()])
        if name in SIGNATURES and have != SIGNATURES[name]:
            out.append(f"{name}: the IR declares {have}, the header {SIGNATURES[name]}")
    return out


def test_the_signature_table_sees_the_runtime() -> None:
    assert len(SIGNATURES) > 500
    assert SIGNATURES["ps_str_isascii"] == ("i64", ["i64", "ptr"])


@pytest.mark.parametrize("probe", PROBES, ids=lambda p: p.stem)
def test_probe_ir_declares_match_the_header_types(probe: Path) -> None:
    try:
        module, _ = lower_file(str(probe))
        ir = emit_llvm(module, standalone=True, wasm=True)
    except IRError as exc:
        pytest.skip(f"not emitted for wasm: {exc}")
    assert not _type_mismatches(ir)


def test_predicate_ir_declares_match_the_header_types(tmp_path: Path) -> None:
    path = tmp_path / "predicates.py"
    path.write_text(PREDICATES, encoding="utf-8")
    module, _ = lower_file(str(path))
    assert not _type_mismatches(emit_llvm(module, standalone=True, wasm=True))


def test_task_bool_ir_declares_match_the_header_types(tmp_path: Path) -> None:
    path = tmp_path / "task_bools.py"
    path.write_text(TASK_BOOLS, encoding="utf-8")
    module, _ = lower_file(str(path))
    assert not _type_mismatches(emit_llvm(module, standalone=True, wasm=True))


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
@pytest.mark.skipif(shutil.which(WASMTIME) is None, reason="wasmtime not on PATH (set PYSC_WASMTIME)")
def test_predicates_run_on_wasm(tmp_path: Path) -> None:
    path = tmp_path / "predicates.py"
    path.write_text(PREDICATES, encoding="utf-8")
    out = tmp_path / "predicates.wasm"
    argv = ["compile", str(path), "--emit", "bin", "--skip-check", "--target", "wasm32-wasi-musl", "-o", str(out)]
    assert main(argv) == 0
    ran = subprocess.run([WASMTIME, str(out)], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    oracle = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True)
    assert ran.stdout == oracle.stdout


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
@pytest.mark.skipif(shutil.which(WASMTIME) is None, reason="wasmtime not on PATH (set PYSC_WASMTIME)")
def test_task_bools_run_on_wasm(tmp_path: Path) -> None:
    path = tmp_path / "task_bools.py"
    path.write_text(TASK_BOOLS, encoding="utf-8")
    out = tmp_path / "task_bools.wasm"
    argv = ["compile", str(path), "--emit", "bin", "--skip-check", "--target", "wasm32-wasi-musl", "-o", str(out)]
    assert main(argv) == 0
    ran = subprocess.run([WASMTIME, str(out)], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    oracle = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True)
    assert ran.stdout == oracle.stdout
