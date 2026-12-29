"""Command line entry point: parser, main and the compile/run/build family."""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

# boxed:begin
import pyscriptc
from pyscriptc import (
    bindeps,
    embed,
    engine_gate,
    island_engine,
    onefile,
    runcache,
    sitedeps,
    stdlibzip,
)

# boxed:end
from pyscriptc.backend_provenance import backend_provenance, is_curated_backend_manifest
from pyscriptc.cli._report import (
    audit_cmd,
    config_cmd,
    coverage_cmd,
    explain_cmd,
    imports_cmd,
    infer_cmd,
    logs_cmd,
    reduce_cmd,
)
from pyscriptc.config import Config, apply_to_args, entry_points, load_config
from pyscriptc.delegate import delegate_compile, delegate_run
from pyscriptc.errors import AuditError, CheckFailed, ExportBoundaryError, FitError, IRError, SpikeError, VersionError
from pyscriptc.ffi_manifest import FfiManifest
from pyscriptc.log import enable_debug, get_logger
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.tirserde import node_to_dict

log = get_logger()

_VERIFY_DEFAULT_TIMEOUT = 60.0
_REDUCE_DEFAULT_TIMEOUT = 120.0


class _LazyTelemetry:
    def __getattr__(self, name: str) -> Any:
        from pyscriptc import telemetry as _t

        tset(globals(), "telemetry", _t)
        return getattr(_t, name)


telemetry: Any = _LazyTelemetry()


def _load_compiler() -> None:
    """Load compiler modules for compilation, verification and analysis commands."""
    global assess, deps, reduce, verify, zigshim
    global run_checker
    global build_report, family_of, render_text
    global Debug, resolve
    global explain, explain_json, explain_message
    global doctor_cmd
    global compile_unit, emit_llvm, link_binary, refuse_unsupported_target, standalone_entry
    global build_library
    global FfiManifestError, load_manifests
    global build_import_report, export_reach, render_import_text
    global validate_module, verify_module, LLVMVerifyError, verify_module_text
    global lower_file, render_fences
    global ANDROID_PAGE_FLAGS, MobileRefusal, is_mobile_target, mobile_target, require_mobile_target
    global lower_directory
    # boxed:begin
    global island_policy
    global boxed_definitions
    global boxed_force_island
    # boxed:end

    if thas(globals(), "lower_file"):
        return

    from pyscriptc import (
        assess as _assess,
    )
    from pyscriptc import (
        deps as _deps,
    )
    from pyscriptc import (
        reduce as _reduce,
    )
    from pyscriptc import (
        verify as _verify,
    )
    from pyscriptc import (
        zigshim as _zigshim,
    )

    # boxed:begin
    from pyscriptc.boxed import boxed_definitions as _boxed_definitions
    from pyscriptc.boxed import boxed_force_island as _boxed_force_island
    from pyscriptc.check import run_checker as _run_checker
    from pyscriptc.coverage import (
        build_report as _build_report,
    )
    from pyscriptc.coverage import (
        family_of as _family_of,
    )
    from pyscriptc.coverage import (
        render_text as _render_text,
    )
    from pyscriptc.debug import Debug as _Debug
    from pyscriptc.debug import resolve as _resolve
    from pyscriptc.diagnostics import explain as _explain
    from pyscriptc.diagnostics import explain_json as _explain_json
    from pyscriptc.diagnostics import explain_message as _explain_message
    from pyscriptc.doctor import doctor_cmd as _doctor_cmd
    from pyscriptc.emit.llvm import (
        compile_unit as _compile_unit,
    )
    from pyscriptc.emit.llvm import (
        emit_llvm as _emit_llvm,
    )
    from pyscriptc.emit.llvm import (
        link_binary as _link_binary,
    )
    from pyscriptc.emit.llvm import (
        refuse_unsupported_target as _refuse_unsupported_target,
    )
    from pyscriptc.emit.llvm import (
        standalone_entry as _standalone_entry,
    )
    from pyscriptc.emitlib import build_library as _build_library
    from pyscriptc.ffi_manifest import (
        FfiManifestError as _FfiManifestError,
    )
    from pyscriptc.ffi_manifest import (
        load_manifests as _load_manifests,
    )
    from pyscriptc.imports import (
        build_report as _build_import_report,
    )
    from pyscriptc.imports import (
        export_reach as _export_reach,
    )
    from pyscriptc.imports import (
        render_text as _render_import_text,
    )
    from pyscriptc.ir import validate_module as _validate_module
    from pyscriptc.irverify import verify_module as _verify_module
    from pyscriptc.llvverify import (
        LLVMVerifyError as _LLVMVerifyError,
    )
    from pyscriptc.llvverify import (
        verify_module_text as _verify_module_text,
    )
    from pyscriptc.lower import lower_file as _lower_file
    from pyscriptc.lower import render_fences as _render_fences
    from pyscriptc.mobile import (
        ANDROID_PAGE_FLAGS as _ANDROID_PAGE_FLAGS,
    )
    from pyscriptc.mobile import (
        MobileRefusal as _MobileRefusal,
    )
    from pyscriptc.mobile import (
        is_mobile_target as _is_mobile_target,
    )
    from pyscriptc.mobile import (
        mobile_target as _mobile_target,
    )
    from pyscriptc.mobile import (
        require_mobile_target as _require_mobile_target,
    )
    from pyscriptc.package import lower_directory as _lower_directory
    from pyscriptc.stdlib_queue import island_policy as _island_policy

    # boxed:end

    assess = _assess
    deps = _deps
    reduce = _reduce
    verify = _verify
    zigshim = _zigshim
    run_checker = _run_checker
    build_report = _build_report
    family_of = _family_of
    render_text = _render_text
    Debug = _Debug
    resolve = _resolve
    explain = _explain
    explain_json = _explain_json
    explain_message = _explain_message
    doctor_cmd = _doctor_cmd
    compile_unit = _compile_unit
    emit_llvm = _emit_llvm
    link_binary = _link_binary
    refuse_unsupported_target = _refuse_unsupported_target
    standalone_entry = _standalone_entry
    build_library = _build_library
    FfiManifestError = _FfiManifestError
    load_manifests = _load_manifests
    build_import_report = _build_import_report
    export_reach = _export_reach
    render_import_text = _render_import_text
    validate_module = _validate_module
    verify_module = _verify_module
    LLVMVerifyError = _LLVMVerifyError
    verify_module_text = _verify_module_text
    lower_file = _lower_file
    render_fences = _render_fences
    ANDROID_PAGE_FLAGS = _ANDROID_PAGE_FLAGS
    MobileRefusal = _MobileRefusal
    is_mobile_target = _is_mobile_target
    require_mobile_target = _require_mobile_target
    mobile_target = _mobile_target
    lower_directory = _lower_directory
    # boxed:begin
    island_policy = _island_policy
    boxed_definitions = _boxed_definitions
    boxed_force_island = _boxed_force_island
    # boxed:end


def __getattr__(name: str) -> Any:
    if name.startswith("__"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    _load_compiler()
    if thas(globals(), name):
        return tacc(globals(), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def build_parser() -> argparse.ArgumentParser:
    pkg_version: str = pyscriptc.__version__
    parser = argparse.ArgumentParser(
        prog="pyscriptc",
        description="Compile a typed Python subset to native code through LLVM.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"pyscriptc {pkg_version} (targets CPython 3.14)",
    )
    common: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="store_true", help="enable DEBUG audit records")
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    emit_help = (
        "output artifact: ir (JSON IR), mir (textual MIR of the leaf slice), llvm (textual LLVM), asm, obj, "
        "bin (the executable artifact; required for a runnable WASI module or component), lib, binding or ext "
        "(a CPython extension module); default llvm"
    )
    target_help = (
        "cross-compilation triple for `zig cc`, e.g. aarch64-linux-gnu.2.39; WASI builds use `--emit bin`: "
        "`wasm32-wasi-musl` emits a WASI preview1 module and `wasm32-wasi-p2` wraps it into a WASI 0.2 "
        "component (needs `wasm-tools` on PATH); `wasm32-wasip2` and `wasm32-wasip3` link components directly "
        "through the pinned wasi-sdk, no wrapper step. The WASI lane is native-only: embedded-CPython island "
        "code, subprocesses and dynamic loading are refused (env PYSC_TARGET)"
    )
    compile_parser: argparse.ArgumentParser = sub.add_parser("compile", help="compile a source file", parents=[common])
    compile_parser.add_argument("source", help="Python file or package directory to compile")
    compile_parser.add_argument(
        "--program",
        action="store_true",
        help="treat the directory as a program (`python -m pkg` parity): `__main__.py` is the "
        "entry point even when the directory has an `__init__.py`, and its modules are "
        "namespaced under the directory name",
    )
    compile_parser.add_argument(
        "--emit",
        choices=("ir", "mir", "llvm", "asm", "obj", "bin", "lib", "binding", "ext"),
        default=None,
        help=emit_help,
    )
    compile_parser.add_argument(
        "--out-dir",
        metavar="DIR",
        help="write artifacts to DIR/<source name> instead of beside the source (useful for directory compiles)",
    )
    compile_parser.add_argument("-o", dest="output", metavar="PATH", help="output path; defaults to the source stem")
    compile_parser.add_argument(
        "--ffi",
        action="append",
        metavar="MANIFEST",
        default=[],
        help="bind a typed extern manifest (TOML) and link its C sources; repeatable. "
        "Also read from the `ffi` key of pyscriptc.toml / PEP 723 metadata",
    )
    compile_parser.add_argument(
        "--allow-read",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a read permission for PATH into the artifact: opens outside every allowed root raise "
        "PermissionError at run time (issue #1686; repeatable, enforcement is per-dimension opt-in)",
    )
    compile_parser.add_argument(
        "--allow-write",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a write permission for PATH into the artifact; repeatable",
    )
    compile_parser.add_argument(
        "--allow-net",
        action="append",
        metavar="HOST[:PORT]",
        default=[],
        help="bake a network egress permission for HOST (any port) or HOST:PORT into the artifact; repeatable",
    )
    compile_parser.add_argument(
        "--deny-exec",
        action="store_true",
        help="bake a subprocess denial into the artifact: every spawn raises PermissionError at run time",
    )
    compile_parser.add_argument(
        "--delegate",
        metavar="NAME|DESCRIPTOR.toml",
        help="hand compilation to a foreign target descriptor (builtin: codon, micropython, mojo)",
    )
    compile_parser.add_argument(
        "--kernel",
        action="append",
        metavar="NAME[.loop]=DECORATOR",
        default=[],
        help="inject a delegate kernel marker into the handoff source; repeatable",
    )
    # boxed:begin
    compile_parser.add_argument(
        "--fallback",
        choices=("cpython",),
        default=None,
        metavar="TIER",
        help="route a function pyscriptc cannot compile to embedded CPython (fallback mode); "
        "the only tier is cpython. Needs libpython and the packages on the host",
    )
    compile_parser.add_argument(
        "--island",
        action="store_true",
        help="deprecated alias of --fallback=cpython (the tiers vocabulary wins, issue #2369): "
        "route every import outside the closed table and every function pyscriptc cannot "
        "compile to embedded CPython (fallback mode)",
    )
    compile_parser.add_argument(
        "--force-island",
        action="store_true",
        help="route the whole program to embedded CPython: no compile-native lowering of any module. "
        "For vendored closures whose modules would split across the planes and refuse at the seam",
    )
    compile_parser.add_argument(
        "--strict",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="promote every compile note to an error: a construct pyscriptc cannot lower "
        "natively refuses the compile (the pre-0.13 behavior) instead of routing to the "
        "embedded-CPython island with a note in the audit stream (issue #2231); "
        "defaults to the PYSC_STRICT environment variable",
    )
    compile_parser.add_argument(
        "--warn",
        nargs="?",
        const="all",
        action="append",
        default=None,
        metavar="SPEC",
        help="print the human warning lines of a compile (default). The optional SPEC is a "
        "comma list selecting diagnostic families, repeatable and applied in order: `all` or "
        "`none` reset the base, a bare PS-code enables that family, `-PSxxxx` disables it "
        "(glue the value with =, e.g. --warn=-PS2007); a selection of only bare codes implies "
        "a none base, so --warn=PS2002 prints just that family (issue #2316). The report "
        "stream is machine data, not warnings, and stays complete either way",
    )
    compile_parser.add_argument(
        "--no-warn",
        action="append_const",
        const="none",
        dest="warn",
        help="silence every human warning line - shorthand for --warn=none",
    )
    compile_parser.add_argument(
        "--strict-modules",
        default="",
        metavar="NAMES",
        help="comma-separated module names whose compile notes promote to errors while "
        "everything else keeps the tiered default: the migration-funnel spelling - pin "
        "strict on the modules already migrated, the rest rides the island loudly but "
        "uncharged (issue #2233). Mutually exclusive with --strict",
    )
    bundling = compile_parser.add_argument_group(
        "bundling",
        "the relocatable-output knobs: what a bundle carries and how it is shaped",
    )
    bundling.add_argument(
        "--embed-python",
        choices=("host", "bundle", "auto"),
        default=None,
        metavar="MODE",
        help="libpython embedded CPython links: host (the compiler interpreter), bundle (the pinned "
        "runtime pack, relocatable output) or auto (host when this interpreter has a shared "
        "libpython, bundle otherwise; the default). Also read from the `embed` key of "
        "[tool.pyscriptc.island]",
    )
    bundling.add_argument(
        "--embed-stdlib",
        choices=stdlibzip.STDLIB_MODES,
        default=None,
        metavar="TRIM",
        help="stdlib trim of a bundle: safe (the default; everything except test, idlelib, "
        "tkinter, turtledemo, ensurepip, pydoc_data, __phello__) or minimal (an opt-in frozen "
        "closure plus allowlist). Also read from the `stdlib` key of [tool.pyscriptc.island]",
    )
    bundling.add_argument(
        "--bundle-exclude",
        action="append",
        default=[],
        metavar="ROOT",
        help="import root a bundle does not carry: the host must provide it "
        "(an optional or native-backed dependency); repeatable",
    )
    compile_parser.add_argument(
        "--island-engine",
        default=None,
        metavar="ENGINE",
        help="island engine descriptor to use (a TOML path, a name searched in PYSC_ISLAND_ENGINES, "
        "or cpython for the built-in embedded-CPython engine); resolved, validated and recorded "
        "in the debug summary. Also read from the `engine` key of [tool.pyscriptc.island]",
    )
    bundling.add_argument(
        "--embed-headers",
        action="store_true",
        help="stage the runtime pack's CPython headers into a bundle: a bundle that is "
        "itself a compiler (the self-compiled pyscriptc) needs Python.h to compile "
        "island programs at run time",
    )
    bundling.add_argument(
        "--onefile",
        action="store_true",
        help="write the bundle as one executable: the payload travels appended to a small "
        "stub, which extracts it into the cache (keyed by the payload's sha256) on the first "
        "run and execs it on every run. Needs --embed-python=bundle",
    )
    bundling.add_argument(
        "--strip-runtime",
        action="store_true",
        help="strip the staged libpython of a bundle: the dynamic symbols the interpreter "
        "exports stay, the debug and static symbols go (about 12 MB on Linux)",
    )
    compile_parser.add_argument(
        "--allow-host-libpython",
        action="store_true",
        help="deprecated spelling of `--embed-python host` (issue #2369), which is the "
        "acceptance itself: the post-link audit warns instead of refusing (issue #1247). "
        "The binary then runs only where that exact interpreter library exists",
    )
    # boxed:end
    compile_parser.add_argument("--call", metavar="FUNC", help="function the generated main calls")
    compile_parser.add_argument(
        "--args",
        metavar="ARGS",
        default="[]",
        help="Python literal list of arguments for --call, parsed with ast.literal_eval",
    )
    compile_parser.add_argument(
        "--run",
        action="store_true",
        help="compile a binary and run it; arguments after `--` go to the binary",
    )
    compile_parser.add_argument(
        "--driver",
        choices=("clang", "zig"),
        default=None,
        help="C toolchain driver; zig means `zig cc` (preferred, required for --target); "
        "env PYSC_CC, defaults to zig if found, else clang",
    )
    compile_parser.add_argument(
        "--target",
        metavar="TRIPLE",
        help=target_help,
    )
    compile_parser.add_argument(
        "--linker",
        choices=("clang", "zig"),
        default=None,
        help="deprecated override of --driver for the final link step (issue #2369: zig cc "
        "drives both steps, so one vocabulary wins); env PYSC_LINKER, defaults to --driver",
    )
    compile_parser.add_argument(
        "--sanitize",
        metavar="LIST",
        default=None,
        help="comma list of sanitizers for the C runtime and the emitted code, e.g. "
        "address,undefined (env PYSC_SANITIZE); needs a binary, so --emit bin only",
    )
    compile_parser.add_argument(
        "--debug-info",
        action="store_true",
        help="emit DWARF debug metadata (source file and line per function and "
        "statement) so lldb/gdb can step in the Python source (env PYSC_DEBUG_INFO)",
    )
    compile_parser.add_argument(
        "--specializations",
        action="store_true",
        help="print the specialization report after lowering: per @specialize-marked "
        "definition, the concrete copies the compiler emitted and the TypeVar "
        "substitution each copy took; exits 0 without linking",
    )
    compile_parser.add_argument(
        "--print",
        dest="print_what",
        choices=("diagnostics",),
        help="print JSON instead of compiling: diagnostics is the coverage report; exit 3 on a refusal",
    )
    compile_parser.add_argument("--skip-check", action="store_true")
    compile_parser.add_argument(
        "--checker",
        choices=("pyrefly", "mypy", "pyright"),
        default="pyrefly",
        help="type-checker preflight; mypy and pyright are deprecated",
    )
    compile_parser.add_argument(
        "--bridge",
        choices=("mypy", "pyrefly"),
        default=None,
        help="feed the checker's inferred-type map to the compiler so unannotated "
        "code compiles; needs mypy installed, or pyrefly for --bridge pyrefly",
    )
    compile_parser.add_argument(
        "--debug",
        nargs="?",
        const="",
        default=None,
        metavar="WHAT",
        help="print a compact stage table to stderr; WHAT is a comma list of "
        "stages,fences,cc,paths,all (also via PYSC_DEBUG)",
    )
    compile_parser.add_argument(
        "--debug-dir",
        metavar="DIR",
        help="write debug artifacts (ir.json, out.ll, cc.sh, summary.json) to DIR",
    )
    compile_parser.add_argument(
        "--timings",
        action="store_true",
        help="deprecated spelling of `--debug timings` (issue #2369): print per-stage "
        "wall times (parse, check, lower, emit, cc/link) to stderr",
    )
    # `check` is compile's analysis half as a command (#2279): same flags, no
    # artifact, no execution. The actions are the compile parser's own objects
    # (the argparse parents mechanism, one level manual so `help` does not
    # clash), so the two surfaces cannot drift.
    check_parser: argparse.ArgumentParser = sub.add_parser(
        "check",
        help="compile diagnostics without artifact or execution: the verdict the compile "
        "would reach, the notes it would write, no output produced",
    )
    for _act in compile_parser._actions:
        if _act.dest == "help":
            continue
        check_parser._add_action(_act)
    check_parser.add_argument("--json", action="store_true", help="print the verdict report as JSON")

    run_parser: argparse.ArgumentParser = sub.add_parser(
        "run", help="compile (cached by content hash) and run; arguments after `--` go to the program", parents=[common]
    )
    run_parser.add_argument("source", help="Python file or package directory to compile and run")
    run_parser.add_argument("--program", action="store_true", help="treat the directory as a program (see compile)")
    # boxed:begin
    run_parser.add_argument(
        "--fallback",
        choices=("cpython",),
        default=None,
        metavar="TIER",
        help="route a function pyscriptc cannot compile to embedded CPython (fallback mode); the only tier is cpython",
    )
    run_parser.add_argument(
        "--island",
        action="store_true",
        help="alias of --fallback=cpython",
    )
    run_parser.add_argument(
        "--strict",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="promote compile notes to errors (see compile --strict)",
    )
    run_parser.add_argument(
        "--strict-modules",
        default="",
        metavar="NAMES",
        help="comma-separated module names whose notes promote to errors (see compile --strict-modules)",
    )
    run_parser.add_argument(
        "--embed-python",
        choices=("host", "bundle", "auto"),
        default=None,
        metavar="MODE",
        help="libpython embedded CPython links (see compile); the run cache keys on it",
    )
    # boxed:end
    # boxed:begin
    run_parser.add_argument(
        "--report",
        nargs="?",
        const=True,
        default=None,
        metavar="FILE.json",
        help="print or write the executed plane map after the run (default: silent)",
    )
    # boxed:end
    run_parser.add_argument("--call", metavar="FUNC", help="function the generated main calls")
    run_parser.add_argument("--args", metavar="ARGS", default="[]", help="Python literal list of arguments for --call")
    run_parser.add_argument(
        "--driver", choices=("clang", "zig"), default=None, metavar="DRIVER", help="C toolchain driver (see compile)"
    )
    run_parser.add_argument("--target", metavar="TRIPLE", help="cross-compilation triple for `zig cc` (see compile)")
    run_parser.add_argument(
        "--linker", choices=("clang", "zig"), default=None, metavar="DRIVER", help="link driver (see compile)"
    )
    run_parser.add_argument(
        "--sanitize",
        metavar="LIST",
        default=None,
        help="comma list of sanitizers for the C runtime and the emitted code (env PYSC_SANITIZE)",
    )
    run_parser.add_argument("--skip-check", action="store_true", help="skip the type-checker preflight")
    run_parser.add_argument(
        "--checker",
        choices=("pyrefly", "mypy", "pyright"),
        default="pyrefly",
        metavar="CHECKER",
        help="type-checker preflight",
    )
    run_parser.add_argument("--no-cache", action="store_true", help="always recompile (env PYSC_NO_RUN_CACHE=1)")
    run_parser.add_argument(
        "--ffi",
        action="append",
        metavar="MANIFEST",
        default=[],
        help="bind a typed extern manifest (TOML) and link its C sources; repeatable",
    )
    run_parser.add_argument(
        "--allow-read",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a read permission for PATH into the artifact (see compile --allow-read); repeatable",
    )
    run_parser.add_argument(
        "--allow-write",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a write permission for PATH into the artifact; repeatable",
    )
    run_parser.add_argument(
        "--allow-net",
        action="append",
        metavar="HOST[:PORT]",
        default=[],
        help="bake a network egress permission for HOST[:PORT] into the artifact; repeatable",
    )
    run_parser.add_argument(
        "--deny-exec",
        action="store_true",
        help="bake a subprocess denial into the artifact",
    )
    run_parser.add_argument(
        "--delegate",
        metavar="NAME|DESCRIPTOR.toml",
        help="run through a foreign target descriptor instead of compiling with pyscriptc",
    )
    run_parser.add_argument(
        "--kernel",
        action="append",
        metavar="NAME[.loop]=DECORATOR",
        default=[],
        help="inject a delegate kernel marker into the handoff source; repeatable",
    )
    verify_parser: argparse.ArgumentParser = sub.add_parser(
        "verify",
        help="compile, run under CPython 3.14 and natively, and diff stdout, stderr and the exit code",
        parents=[common],
    )
    verify_parser.add_argument("source", help="Python file or package directory to compile")
    verify_parser.add_argument("--call", metavar="FUNC", help="function to call on both sides, not the program entry")
    verify_parser.add_argument("--args", metavar="ARGS", default="[]", help="Python literal args list for --call")
    verify_parser.add_argument(
        "--input",
        metavar="FILE",
        help="feed FILE's bytes on stdin to both runs (default: an empty stdin, so input() sees EOF)",
    )
    verify_parser.add_argument("--json", action="store_true", help="print the receipt as JSON instead of text")
    verify_parser.add_argument(
        "--timeout",
        type=float,
        default=_VERIFY_DEFAULT_TIMEOUT,
        metavar="S",
        help=f"seconds each run may take before it is a divergence (default {_VERIFY_DEFAULT_TIMEOUT:g})",
    )
    verify_parser.add_argument("--program", action="store_true", help="treat the directory as a program (see compile)")
    verify_parser.add_argument(
        "--driver", choices=("clang", "zig"), default=None, metavar="DRIVER", help="C toolchain driver (see compile)"
    )
    verify_parser.add_argument("--target", metavar="TRIPLE", help="cross-compilation triple for `zig cc` (see compile)")
    verify_parser.add_argument(
        "--linker", choices=("clang", "zig"), default=None, metavar="DRIVER", help="link driver (see compile)"
    )
    verify_parser.add_argument("--skip-check", action="store_true", help="skip the type-checker preflight")
    verify_parser.add_argument(
        "--checker",
        choices=("pyrefly", "mypy", "pyright"),
        default="pyrefly",
        metavar="CHECKER",
        help="type-checker preflight",
    )
    verify_parser.add_argument("--no-cache", action="store_true", help="always recompile (env PYSC_NO_RUN_CACHE=1)")
    verify_parser.add_argument(
        "--oracle-version",
        metavar="X.Y",
        default=None,
        help=(
            "use an oracle of that CPython minor instead of the pinned 3.14 (3.11 through 3.13; "
            "parity is then meaningful only for the subset both share)"
        ),
    )
    verify_parser.add_argument(
        "--ffi",
        action="append",
        metavar="MANIFEST",
        default=[],
        help="bind a typed extern manifest (TOML) and link its C sources; repeatable",
    )
    verify_parser.add_argument(
        "--allow-read",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a read permission for PATH into the artifact (see compile --allow-read); repeatable",
    )
    verify_parser.add_argument(
        "--allow-write",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a write permission for PATH into the artifact; repeatable",
    )
    verify_parser.add_argument(
        "--allow-net",
        action="append",
        metavar="HOST[:PORT]",
        default=[],
        help="bake a network egress permission for HOST[:PORT] into the artifact; repeatable",
    )
    verify_parser.add_argument(
        "--deny-exec",
        action="store_true",
        help="bake a subprocess denial into the artifact",
    )
    verify_parser.set_defaults(sanitize=None, debug_info=False)
    prove_parser: argparse.ArgumentParser = sub.add_parser(
        "prove",
        help="statically discharge requires/ensures/assert contracts through bounded mir verification (experimental)",
        parents=[common],
    )
    prove_parser.add_argument("source", nargs="+", help="Python file(s) to verify")
    prove_parser.add_argument(
        "--bound",
        type=int,
        default=8,
        metavar="N",
        help="per-block loop activation bound (default 8); loops past it report incomplete, never silent",
    )
    assess_parser: argparse.ArgumentParser = sub.add_parser(
        "assess",
        help="assess any script, library or app for native gains and fallback routes",
        parents=[common],
    )
    assess_parser.add_argument("source", help="script, package directory or app")
    assess_parser.add_argument("--json", action="store_true", help="print the assessment report as JSON")
    assess_parser.add_argument(
        "--all",
        action="store_true",
        help="print the full report without capping refusals (default top-3 per root cause)",
    )
    assess_parser.add_argument(
        "--island-engine",
        default=None,
        metavar="ENGINE",
        help="island engine to report the capability surface against (same syntax as "
        "compile --island-engine); when the engine carries a manifest, the report gains "
        "an engine capability section; also read from [tool.pyscriptc.island] engine",
    )
    assess_parser.add_argument(
        "--bench",
        action="store_true",
        help="time CPython against native binary on compilable entry points and print ratio",
    )
    assess_parser.add_argument(
        "--verify",
        action="store_true",
        help="run differential verify on compilable entry points and show receipt inline",
    )
    assess_parser.add_argument("--call", metavar="FUNC", help="function to call on entry points, not the program entry")
    assess_parser.add_argument("--args", metavar="ARGS", default="[]", help="Python literal args list for --call")
    assess_parser.add_argument("--input", metavar="FILE", help="feed FILE's bytes on stdin to verify and bench")
    assess_parser.add_argument(
        "--timeout",
        type=float,
        default=_VERIFY_DEFAULT_TIMEOUT,
        metavar="S",
        help=f"seconds each run may take (default {_VERIFY_DEFAULT_TIMEOUT:g})",
    )
    assess_parser.add_argument("--program", action="store_true", help="treat the directory as a program")
    assess_parser.add_argument(
        "--driver", choices=("clang", "zig"), default=None, metavar="DRIVER", help="C toolchain driver (see compile)"
    )
    assess_parser.add_argument("--target", metavar="TRIPLE", help="cross-compilation triple for `zig cc` (see compile)")
    assess_parser.add_argument(
        "--linker", choices=("clang", "zig"), default=None, metavar="DRIVER", help="link driver (see compile)"
    )
    assess_parser.add_argument(
        "--exclude",
        action="append",
        metavar="PATH",
        help="drop PATH (a file or directory, relative to the source) from the assessment; "
        "repeatable. Fixture trees, test venvs and generated code are the intended rows - "
        "they are not the app, and measuring them inverts the verdict",
    )
    assess_parser.add_argument("--skip-check", action="store_true", help="skip the type-checker preflight")
    assess_parser.add_argument(
        "--checker",
        choices=("pyrefly", "mypy", "pyright"),
        default="pyrefly",
        metavar="CHECKER",
        help="type-checker preflight",
    )
    assess_parser.add_argument("--no-cache", action="store_true", help="always recompile (env PYSC_NO_RUN_CACHE=1)")
    assess_parser.add_argument(
        "--ffi",
        action="append",
        metavar="MANIFEST",
        default=[],
        help="bind a typed extern manifest (TOML) and link its C sources; repeatable",
    )
    assess_parser.add_argument(
        "--allow-read",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a read permission for PATH into the artifact (see compile --allow-read); repeatable",
    )
    assess_parser.add_argument(
        "--allow-write",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a write permission for PATH into the artifact; repeatable",
    )
    assess_parser.add_argument(
        "--allow-net",
        action="append",
        metavar="HOST[:PORT]",
        default=[],
        help="bake a network egress permission for HOST[:PORT] into the artifact; repeatable",
    )
    assess_parser.add_argument(
        "--deny-exec",
        action="store_true",
        help="bake a subprocess denial into the artifact",
    )
    assess_parser.set_defaults(sanitize=None, debug_info=False)
    audit_parser: argparse.ArgumentParser = sub.add_parser(
        "audit",
        help="the analysis surface: one JSON envelope of assess/coverage/imports/config/infer sections",
        parents=[common],
    )
    audit_parser.add_argument("source", help="script, package directory or app")
    audit_parser.add_argument(
        "--json", action="store_true", help="print the envelope as JSON (default when several sections run)"
    )
    audit_parser.add_argument(
        "--assess", action="store_true", help="include the assess section (default when no selector is given)"
    )
    audit_parser.add_argument("--coverage", action="store_true", help="include the fence-census section")
    audit_parser.add_argument("--imports", action="store_true", help="include the import-lane section")
    audit_parser.add_argument("--config", action="store_true", help="include the resolved-configuration section")
    audit_parser.add_argument("--infer", action="store_true", help="include the checker-pin coverage section")
    audit_parser.add_argument(
        "--bench", action="store_true", help="assess section: time CPython against native on compilable entry points"
    )
    audit_parser.add_argument(
        "--verify", action="store_true", help="assess section: run differential verify on compilable entry points"
    )
    audit_parser.add_argument("--call", metavar="FUNC", help="assess section: function to call on entry points")
    audit_parser.add_argument(
        "--args", metavar="ARGS", default="[]", help="assess section: Python literal args list for --call"
    )
    audit_parser.add_argument(
        "--input", metavar="FILE", help="assess section: feed FILE's bytes on stdin to verify and bench"
    )
    audit_parser.add_argument(
        "--timeout",
        type=float,
        default=_VERIFY_DEFAULT_TIMEOUT,
        metavar="S",
        help=f"seconds each assess-section run may take (default {_VERIFY_DEFAULT_TIMEOUT:g})",
    )
    audit_parser.add_argument(
        "--exclude",
        action="append",
        metavar="PATH",
        help="drop PATH from the assess section; repeatable",
    )

    coverage_parser: argparse.ArgumentParser = sub.add_parser(
        "coverage", help="report everything a file or package tree cannot compile", parents=[common]
    )
    coverage_parser.add_argument("source", help="Python file or package directory to report on")
    coverage_parser.add_argument("--json", action="store_true", help="print the report as JSON")
    coverage_parser.add_argument(
        "--fail-on",
        choices=("blockers", "any"),
        help="exit 1 when root refusals (blockers) or any refusal (any) exist; default always exits 0",
    )
    infer_parser: argparse.ArgumentParser = sub.add_parser(
        "infer",
        help="prove types for a package with the checker and show what lowering gained",
        parents=[common],
    )
    infer_parser.add_argument("source", help="a package directory (or a file's tree) to infer over")
    infer_parser.add_argument("--json", action="store_true", help="print the report as JSON")
    infer_parser.add_argument(
        "--report",
        action="store_true",
        help="print the inference coverage report: unannotated, pinned and unpinned parameters "
        "and the pin rate per module plus a tree total, plus the typing findings section "
        "(diagnostics only, no behavior change)",
    )
    infer_parser.add_argument(
        "--overlay",
        metavar="FILE",
        help="write the inferred annotations to FILE as a sidecar the user can apply",
    )
    infer_parser.add_argument(
        "--bridge", choices=("pyrefly", "own"), default="pyrefly", help="inference arm to run (default: pyrefly)"
    )
    config_parser: argparse.ArgumentParser = sub.add_parser(
        "config", help="show the resolved config for a source", parents=[common]
    )
    config_parser.add_argument("source", help="Python file, pyproject.toml or directory")
    config_parser.add_argument("--json", action="store_true", help="print the resolved config as JSON")
    explain_parser: argparse.ArgumentParser = sub.add_parser(
        "explain", help="describe a diagnostic code", parents=[common]
    )
    explain_parser.add_argument("code", help="a PSxxxx diagnostic code, for example PS2001")
    explain_parser.add_argument("--json", action="store_true", help="print the entry as JSON")
    explain_parser.add_argument(
        "--message",
        metavar="LINE",
        help="the raw fence line; the entry's message-keyed triggers pick the exact recipe",
    )
    imports_parser: argparse.ArgumentParser = sub.add_parser(
        "imports", help="classify every import of a file or package tree into a compat lane", parents=[common]
    )
    imports_parser.add_argument("source", help="Python file or package directory to classify")
    imports_parser.add_argument("--json", action="store_true", help="print the report as JSON")
    imports_parser.add_argument(
        "--reach",
        metavar="FILE",
        help="append the embedded-CPython reach share to a JSON file (the compat ledger reads it)",
    )
    imports_parser.add_argument(
        "--island-engine",
        default=None,
        metavar="ENGINE",
        help="island engine to report the capability surface against (same syntax as "
        "compile --island-engine); when the engine carries a manifest, imports gain "
        "an engine availability note; also read from [tool.pyscriptc.island] engine",
    )
    reduce_parser: argparse.ArgumentParser = sub.add_parser("reduce", parents=[common])
    reduce_parser.add_argument("source", help="the Python file to shrink")
    group = reduce_parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--predicate",
        metavar="CMD",
        help="shell command run on each candidate file; it exits 0 when the candidate still "
        "reproduces (the candidate path arrives in $PSC_SOURCE)",
    )
    group.add_argument("--fence", metavar="CODE", help="shorthand: compiling still reports a refusal with this code")
    group.add_argument("--crash", action="store_true", help="shorthand: compiling still raises a non-refusal error")
    reduce_parser.add_argument(
        "--timeout",
        type=float,
        default=_REDUCE_DEFAULT_TIMEOUT,
        help=f"seconds per --predicate command (default {_REDUCE_DEFAULT_TIMEOUT:g})",
    )
    reduce_parser.add_argument("--steps", type=int, default=10_000, help="cap on removal attempts (default 10000)")
    reduce_parser.add_argument(
        "--print", action="store_true", help="print the reduced source instead of writing FILE.min.py"
    )
    reduce_parser.add_argument("--json", action="store_true", help="print the removal log as JSON")
    build_parser: argparse.ArgumentParser = sub.add_parser(
        "build", help="project mode: one binary per [project.scripts] entry point", parents=[common]
    )
    build_parser.add_argument(
        "directory",
        nargs="?",
        default=".",
        metavar="FILE|DIR",
        help="the Python file or project directory to build (default .); "
        "a file compiles single, a directory builds the project's scripts",
    )
    build_parser.add_argument("--script", help="build only this console script; default every script")
    build_parser.add_argument("--out-dir", metavar="DIR", help="write the binaries to DIR instead of <project>/build")
    build_parser.add_argument(
        "--driver", choices=("clang", "zig"), default=None, metavar="DRIVER", help="C toolchain driver (see compile)"
    )
    build_parser.add_argument("--target", metavar="TRIPLE", help=target_help)
    build_parser.add_argument(
        "--linker", choices=("clang", "zig"), default=None, metavar="DRIVER", help="link driver (see compile)"
    )
    build_parser.add_argument(
        "--ffi",
        action="append",
        metavar="MANIFEST",
        default=[],
        help="bind a typed extern manifest (TOML) and link its C sources; repeatable (see compile --ffi)",
    )
    build_parser.add_argument(
        "--allow-read",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a read permission for PATH into the artifact (see compile --allow-read); repeatable",
    )
    build_parser.add_argument(
        "--allow-write",
        action="append",
        metavar="PATH",
        default=[],
        help="bake a write permission for PATH into the artifact; repeatable",
    )
    build_parser.add_argument(
        "--allow-net",
        action="append",
        metavar="HOST[:PORT]",
        default=[],
        help="bake a network egress permission for HOST[:PORT] into the artifact; repeatable",
    )
    build_parser.add_argument(
        "--deny-exec",
        action="store_true",
        help="bake a subprocess denial into the artifact",
    )
    # boxed:begin
    build_parser.add_argument(
        "--fallback",
        choices=("cpython",),
        default=None,
        metavar="TIER",
        help="route unlowered code to embedded CPython (see compile --fallback)",
    )
    build_parser.add_argument(
        "--island",
        action="store_true",
        help="alias of --fallback=cpython (see compile --island)",
    )
    build_parser.add_argument(
        "--force-island",
        action="store_true",
        help="route the whole program to embedded CPython (see compile --force-island)",
    )
    build_parser.add_argument(
        "--strict",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="promote compile notes to errors (see compile --strict)",
    )
    build_parser.add_argument(
        "--warn",
        nargs="?",
        const="all",
        action="append",
        default=None,
        metavar="SPEC",
        help="print the human warning lines of a compile (default). The optional SPEC is a "
        "comma list selecting diagnostic families, repeatable and applied in order: `all` or "
        "`none` reset the base, a bare PS-code enables that family, `-PSxxxx` disables it "
        "(glue the value with =, e.g. --warn=-PS2007); a selection of only bare codes implies "
        "a none base, so --warn=PS2002 prints just that family (issue #2316). The report "
        "stream is machine data, not warnings, and stays complete either way",
    )
    build_parser.add_argument(
        "--no-warn",
        action="append_const",
        const="none",
        dest="warn",
        help="silence every human warning line - shorthand for --warn=none",
    )
    build_parser.add_argument(
        "--strict-modules",
        default="",
        metavar="NAMES",
        help="comma-separated module names whose notes promote to errors (see compile --strict-modules)",
    )
    build_parser.add_argument(
        "--embed-python",
        choices=("host", "bundle", "auto"),
        default=None,
        metavar="MODE",
        help="libpython embedded CPython links (see compile --embed-python)",
    )
    build_parser.add_argument(
        "--embed-stdlib",
        choices=stdlibzip.STDLIB_MODES,
        default=None,
        metavar="TRIM",
        help="stdlib trim of a bundle (see compile --embed-stdlib)",
    )
    build_parser.add_argument(
        "--bundle-exclude",
        action="append",
        default=[],
        metavar="ROOT",
        help="import root a bundle does not carry; repeatable (see compile --bundle-exclude)",
    )
    build_parser.add_argument(
        "--island-engine",
        default=None,
        metavar="ENGINE",
        help="island engine descriptor to use (see compile --island-engine)",
    )
    build_parser.add_argument(
        "--embed-headers",
        action="store_true",
        help="stage the runtime pack's CPython headers into a bundle (see compile --embed-headers)",
    )
    build_parser.add_argument(
        "--onefile",
        action="store_true",
        help="write each bundle as one executable; needs --embed-python=bundle (see compile --onefile)",
    )
    build_parser.add_argument(
        "--strip-runtime",
        action="store_true",
        help="strip the staged libpython of a bundle (see compile --strip-runtime)",
    )
    build_parser.add_argument(
        "--allow-host-libpython",
        action="store_true",
        help="accept a binary that links the build host's libpython (see compile --allow-host-libpython)",
    )
    # boxed:end
    build_parser.add_argument(
        "--sanitize",
        metavar="LIST",
        default=None,
        help="comma list of sanitizers for the C runtime and the emitted code (see compile --sanitize)",
    )
    build_parser.add_argument(
        "--debug-info",
        action="store_true",
        help="emit DWARF debug metadata (see compile --debug-info)",
    )
    build_parser.add_argument(
        "--debug",
        nargs="?",
        const="",
        default=None,
        metavar="WHAT",
        help="print a compact stage table to stderr (see compile --debug)",
    )
    build_parser.add_argument(
        "--debug-dir",
        metavar="DIR",
        help="write debug artifacts (ir.json, out.ll, cc.sh, summary.json) to DIR",
    )
    build_parser.add_argument(
        "--timings",
        action="store_true",
        help="print per-stage wall times to stderr (see compile --timings)",
    )
    build_parser.add_argument("--skip-check", action="store_true", help="skip the type-checker preflight")
    build_parser.add_argument(
        "--checker",
        choices=("pyrefly", "mypy", "pyright"),
        default="pyrefly",
        metavar="CHECKER",
        help="type-checker preflight",
    )
    # consolidated single-file mode (issue #2280): the file positional
    # takes the compile pipeline's flags verbatim
    build_parser.add_argument("-o", dest="output", metavar="PATH", help="output path; defaults to the source stem")
    build_parser.add_argument(
        "--emit",
        choices=("ir", "mir", "llvm", "asm", "obj", "bin", "lib", "binding", "ext"),
        default=None,
        help=emit_help,
    )
    build_parser.add_argument(
        "--run",
        action="store_true",
        help="compile a binary and run it; arguments after `--` go to the binary",
    )
    build_parser.add_argument(
        "--print",
        dest="print_what",
        choices=("diagnostics",),
        help="print JSON instead of compiling: diagnostics is the coverage report; exit 3 on a refusal",
    )
    build_parser.add_argument(
        "--args",
        metavar="ARGS",
        default="[]",
        help="Python literal list of arguments for --call, parsed with ast.literal_eval",
    )
    build_parser.add_argument(
        "--bridge",
        choices=("mypy", "pyrefly"),
        default=None,
        help="feed the checker's inferred-type map to the compiler so unannotated "
        "code compiles; needs mypy installed, or pyrefly for --bridge pyrefly",
    )
    build_parser.add_argument("--call", metavar="FUNC", help="function the generated main calls")
    build_parser.add_argument(
        "--delegate",
        metavar="NAME|DESCRIPTOR.toml",
        help="hand compilation to a foreign target descriptor (builtin: codon, micropython, mojo)",
    )
    build_parser.add_argument(
        "--kernel",
        action="append",
        metavar="NAME[.loop]=DECORATOR",
        default=[],
        help="inject a delegate kernel marker into the handoff source; repeatable",
    )
    build_parser.add_argument(
        "--program",
        action="store_true",
        help="treat the directory as a program (`python -m pkg` parity): `__main__.py` is the "
        "entry point even when the directory has an `__init__.py`, and its modules are "
        "namespaced under the directory name",
    )
    build_parser.add_argument(
        "--specializations",
        action="store_true",
        help="print the specialization report after lowering: per @specialize-marked "
        "definition, the concrete copies the compiler emitted and the TypeVar "
        "substitution each copy took; exits 0 without linking",
    )
    sub.add_parser("logs", help="print the audit-log path and its last lines", parents=[common])
    telemetry_parser: argparse.ArgumentParser = sub.add_parser("telemetry", help="usage metrics opt-out")
    telemetry_parser.add_argument("action", choices=("disable", "enable", "status", "reset-id"), help="what to do")
    doctor_parser: argparse.ArgumentParser = sub.add_parser(
        "doctor", help="report toolchain, cache and install shape", parents=[common]
    )
    doctor_parser.add_argument("--json", action="store_true", help="print the report as JSON")
    doctor_parser.add_argument(
        "--logs",
        action="store_true",
        help="print the audit-log path and its last lines instead of the environment report",
    )
    doctor_parser.add_argument(
        "--telemetry",
        nargs="?",
        const="status",
        choices=("disable", "enable", "status", "reset-id"),
        default=None,
        help="read or set usage-metrics consent (the telemetry command's operations)",
    )
    deps_parser: argparse.ArgumentParser = sub.add_parser(
        "deps",
        help="resolve a project's declared PyPI dependencies and cache pure-Python wheels",
        parents=[common],
    )
    deps_parser.add_argument("source", help="a script, a project directory, or a pyproject, requirements or lock file")
    deps_parser.add_argument("--json", action="store_true", help="print the report as JSON")
    deps_parser.add_argument("--frozen", action="store_true", help="use the existing lock, never resolve")
    deps_parser.add_argument("--upgrade", action="store_true", help="re-resolve to the newest allowed versions")
    deps_parser.add_argument("--offline", action="store_true", help="no network: uv offline, cached wheels only")
    deps_parser.add_argument("--no-download", action="store_true", help="classify from wheel tags only")
    deps_parser.add_argument(
        "--cache-dir", metavar="DIR", help="cache root (env PYSC_CACHE_DIR, default ~/.cache/pyscriptc)"
    )
    # boxed:begin
    embed_parser: argparse.ArgumentParser = sub.add_parser(
        "embed",
        help="manage the pinned CPython and PyPy runtime packs",
        parents=[common],
    )
    embed_sub: argparse.ArgumentParser = embed_parser.add_subparsers(dest="embed_cmd", required=True)
    fetch_parser: argparse.ArgumentParser = embed_sub.add_parser(
        "fetch", help="download, verify and unpack the runtime pack"
    )
    fetch_parser.add_argument(
        "--platform", metavar="PLATFORM", default=None, help="pack platform (default: this machine)"
    )
    fetch_parser.add_argument("--force", action="store_true", help="re-download even when the pack is cached")
    # Issue #668: the PyPy pack is a second pack in the same lock, fetched
    # the same way. The flag names it; without it the fetch is the CPython
    # pack the bundle mode needs.
    fetch_parser.add_argument(
        "--pypy", action="store_true", help="fetch the pinned PyPy runtime pack (the island engine's)"
    )
    # boxed:end
    return parser


def _deprecation_note(old: str, new: str, unit: str = "report") -> None:
    """The casualty-shim pointer of the consolidated surface (issue #2280).

    One line per invocation, the exact migration spelled. PYSC_NO_DEPRECATION
    silences the pointers - the environment knob of the same shape as
    PYTHONWARNINGS: the suite and wrapper tooling pin it, users read the
    pointer until the alias retires.
    """

    if tget(os.environ, "PYSC_NO_DEPRECATION", "") in ("", "0", "false", "no"):
        print(
            f"note: `{old}` is deprecated; `{new}` carries the same {unit} (the alias retires next release)",
            file=sys.stderr,
        )


def _surface_deprecations(raw: list[str]) -> None:
    """The retired flag spellings of the options consolidation (issue #2369).

    Scanned over the raw argv rather than the parsed namespace so a config
    file that resolves the same surface never raises the note: the pointer
    belongs to the spelling the user typed, and only while the spelling
    still parses. `--island` is one vocabulary with `--fallback=cpython`
    (the machine-complete tiers win), `--linker` folds into `--driver`
    (zig cc drives both steps), `--timings` folds into `--debug timings`,
    and `--allow-host-libpython` is what `--embed-python host` means.
    """
    pairs = (
        ("--allow-host-libpython", "--embed-python host", "acceptance"),
        ("--island", "--fallback=cpython", "routing"),
        ("--timings", "--debug timings", "report"),
    )
    for token in raw:
        for old_flag, new_flag, unit in pairs:
            if token == old_flag:
                _deprecation_note(old_flag, new_flag, unit)
        if token == "--linker" or token.startswith("--linker="):
            _deprecation_note("--linker", "--driver", "toolchain")


def main(argv: list[str] | None = None) -> int:
    # The native driver re-exec: opt-in, fast no-op otherwise. Imported
    # lazily so the interpreter driver never pays the module cost.
    from pyscriptc.drivercache import maybe_reexec

    maybe_reexec()
    parser = build_parser()
    try:
        raw = list(sys.argv[1:] if argv is None else argv)
        run_argv: list[str] = []
        if thas(raw, "--"):
            split = raw.index("--")
            raw, run_argv = raw[:split], raw[split + 1 :]
        # boxed:begin
        # Fix #622: `run --report` must not swallow the source positional.
        # If `--report` is followed by a token that is the only positional
        # argument on the command line, that token is `source` and `--report` is bare.
        if thas(raw, "run") and thas(raw, "--report"):
            run_idx = raw.index("run")
            rep_idx = raw.index("--report")
            if rep_idx > run_idx and rep_idx + 1 < len(raw) and not raw[rep_idx + 1].startswith("-"):
                one_arg_flags = {
                    opt
                    for act in tacc(parser._subparsers._group_actions[0].choices, "run")._actions
                    for opt in act.option_strings
                    if act.nargs is None and not isinstance(act, (argparse._StoreTrueAction, argparse._HelpAction))
                }
                positionals: list[str] = []
                i = run_idx + 1
                while i < len(raw):
                    token = raw[i]
                    if token == "--report":
                        i += 1
                        continue
                    if token.startswith("-"):
                        if thas(token, "="):
                            i += 1
                        elif token in one_arg_flags:
                            i += 2
                        else:
                            i += 1
                    else:
                        positionals.append(token)
                        i += 1
                if len(positionals) == 1:
                    target_pos = positionals[0]
                    raw.remove("--report")
                    target_idx = raw.index(target_pos)
                    raw.insert(target_idx + 1, "--report")
        # boxed:end
        args = parser.parse_args(raw)
        _surface_deprecations(raw)
        args.run_argv = run_argv
        if run_argv and not (args.cmd in ("verify", "run", "assess", "audit") or (args.cmd == "compile" and args.run)):
            parser.error("arguments after `--` need `run`, `compile --run`, `verify`, `assess` or `audit`")
        if getattr(args, "verbose", False):
            enable_debug()
        log.info("cli.invoke", cmd=args.cmd)
        if args.cmd != "telemetry":
            telemetry.maybe_print_notice()
            telemetry.track("cli.invoked", {"subcommand": args.cmd, **telemetry.base_properties()})
        if args.cmd == "compile":
            _load_compiler()
            from pyscriptc import cli as _cli_pkg

            _deprecation_note("compile", "build <file>", "pipeline")
            return _cli_pkg.compile_cmd(args)
        if args.cmd == "check":
            _load_compiler()
            return check_cmd(args)
        if args.cmd == "run":
            return run_cmd(args)
        if args.cmd == "verify":
            _load_compiler()
            return verify_cmd(args)
        if args.cmd == "prove":
            _load_compiler()
            return prove_cmd(args)
        if args.cmd == "audit":
            _load_compiler()
            return audit_cmd(args)
        if args.cmd == "assess":
            _load_compiler()
            _deprecation_note("assess", "audit")
            return assess_cmd(args)
        if args.cmd == "coverage":
            _load_compiler()
            _deprecation_note("coverage", "audit --coverage", "report")
            return coverage_cmd(args)
        if args.cmd == "infer":
            _load_compiler()
            _deprecation_note("infer", "audit --infer")
            return infer_cmd(args)
        if args.cmd == "imports":
            _load_compiler()
            _deprecation_note("imports", "audit --imports", "report")
            return imports_cmd(args)
        if args.cmd == "config":
            _deprecation_note("config", "audit --config", "report")
            return config_cmd(args)
        if args.cmd == "reduce":
            _load_compiler()
            return reduce_cmd(args)
        if args.cmd == "build":
            _load_compiler()
            return build_cmd(args)
        if args.cmd == "explain":
            _load_compiler()
            return explain_cmd(args)
        if args.cmd == "logs":
            _deprecation_note("logs", "doctor --logs", "tail")
            return logs_cmd(args)
        if args.cmd == "doctor":
            if args.logs:
                return logs_cmd(args)
            if args.telemetry is not None:
                return telemetry.telemetry_cmd(args.telemetry)
            _load_compiler()
            return doctor_cmd(args.json)
        if args.cmd == "deps":
            _load_compiler()
            return deps.deps_cmd(args)
        if args.cmd == "telemetry":
            _deprecation_note("telemetry", "doctor --telemetry", "operations")
            return telemetry.telemetry_cmd(args.action)
        # boxed:begin
        if args.cmd == "embed":
            return embed_cmd(args)
        # boxed:end
    except CheckFailed as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (VersionError, FitError) as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except SpikeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    # boxed:begin
    except (embed.EmbedError, sitedeps.SiteError, onefile.OnefileError) as exc:
        # Issues #661 and #662: a bundle compile that cannot get its pack (or
        # that carries a native dependency) is a user-facing refusal, not a
        # crash: one line naming `pyscriptc embed fetch`, no traceback.
        print(str(exc), file=sys.stderr)
        return 1
    # boxed:end
    finally:
        # Deliver queued events before the interpreter tears the daemon threads
        # down; bounded (see telemetry._FLUSH_BUDGET_S) so it never stalls the CLI.
        telemetry.flush()
    return 2


def embed_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc embed fetch`: download, verify and unpack the pinned runtime pack."""
    if args.embed_cmd != "fetch":
        raise IRError(f"unknown embed command {args.embed_cmd!r} (known: fetch)")
    if getattr(args, "pypy", False):
        return _embed_fetch_pypy(args)
    pack = embed.lock_pack(getattr(args, "platform", None))
    directory: Path = embed.pack_dir(pack)
    if embed.pack_is_ready(pack) and not args.force:
        print(f"runtime pack already present: {directory}")
        return 0
    if embed.pack_is_ready(pack) and args.force:
        print(f"re-fetching runtime pack {pack.pack_id}", file=sys.stderr)
    else:
        print(
            f"fetching runtime pack {pack.pack_id} ({pack.cpython}, {pack.release})",
            file=sys.stderr,
        )
    embed.fetch(pack, force=args.force)
    print(f"runtime pack ready: {directory}")
    return 0


def _embed_fetch_pypy(args: argparse.Namespace) -> int:
    """`pyscriptc embed fetch --pypy`: the pinned PyPy pack (issue #668).

    The PyPy pack is a second lock table, fetched and verified the same
    way as the CPython one. The compile path fetches it on demand; this
    is the ahead-of-time route for an air-gapped machine.
    """
    pack = embed.lock_pypy_pack(getattr(args, "platform", None))
    directory: Path = embed.pypy_pack_dir(pack)
    if embed.pypy_pack_is_ready(pack) and not args.force:
        print(f"pypy runtime pack already present: {directory}")
        return 0
    if embed.pypy_pack_is_ready(pack) and args.force:
        print(f"re-fetching pypy runtime pack {pack.pack_id}", file=sys.stderr)
    else:
        print(
            f"fetching pypy runtime pack {pack.pack_id} (PyPy {pack.version}, python {pack.python})",
            file=sys.stderr,
        )
    embed.fetch_pypy(pack, force=args.force)
    print(f"pypy runtime pack ready: {directory}")
    return 0


def _rmtree_quietly(target: Path) -> None:
    """`shutil.rmtree(target, ignore_errors=True)`.

    The lowered `rmtree` takes one `str` and no keywords, so the missing
    `ignore_errors` is the `except OSError: pass` around it.
    """

    try:
        shutil.rmtree(str(target))
    except OSError:
        pass


def run_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc run FILE [-- args]`: compile once per content hash, then run the cached binary."""
    started = time.monotonic()
    _apply_env_defaults(args)
    # boxed:begin
    # A bundle link writes a directory (`name/bin/name` plus `name/lib/`), not
    # a single file, so it does not fit the run cache's one-binary-per-key
    # shape. The compile command is the way to make a bundle.
    if getattr(args, "embed_python", None) == "bundle":
        raise IRError(
            "--embed-python=bundle writes a relocatable directory and does not fit the run cache; "
            "use `pyscriptc compile --embed-python=bundle -o OUT/name` and run OUT/name/bin/name"
        )
    # boxed:end
    source: Path = Path(args.source)
    if not source.exists():
        raise IRError(f"source not found: {source}")
    if getattr(args, "delegate", None):
        return delegate_run(args, source)
    run_argv: list[str] = getattr(args, "run_argv")  # noqa: B009 - lowered getattr reads the Namespace slot
    run_env = _run_environment(source)
    use_cache: bool = runcache.enabled() and not args.no_cache
    key = _run_key(args)
    name: str = (source.resolve().name if source.is_dir() else source.stem) or "app"
    binary: Path = runcache.binary_path(key, name)
    if use_cache and binary.is_file():
        log.info("run.cache_hit", key=key, binary=str(binary))
        code: int = _exec_binary(binary, run_argv, env=run_env)
        _track_run(
            args,
            code,
            duration_ms=int((time.monotonic() - started) * 1000),
            cache_hit=True,
            binary_bytes=_binary_size(binary),
        )
        # boxed:begin
        if getattr(args, "report", None):
            _handle_run_report(args.report, binary, source)
        # boxed:end
        return code
    build: Path = runcache.cache_dir() / f".build-{os.getpid()}-{key}"
    _rmtree_quietly(build)
    build.mkdir(parents=True, exist_ok=True)
    try:
        code: int = _build_for_run(args, build / name)
        if code != 0:
            return code
        if use_cache:
            # The compile may have written the dependency cache lock, which is
            # part of the key: store under the key the next run will compute.
            final_key = _run_key(args)
            if final_key != key:
                key = final_key
                binary = runcache.binary_path(key, name)
            try:
                os.replace(str(build), str(binary.parent))
                log.info("run.cache_store", key=key, binary=str(binary))
            except OSError:
                # another run stored the same content first; build stays ours to run and clean
                if not binary.is_file():
                    raise
            else:
                code: int = _exec_binary(binary, run_argv, env=run_env)
                _track_run(
                    args,
                    code,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    cache_hit=False,
                    binary_bytes=_binary_size(binary),
                )
                # boxed:begin
                if getattr(args, "report", None):
                    _handle_run_report(args.report, binary, source)
                # boxed:end
                return code
        code: int = _exec_binary(build / name, run_argv, env=run_env)
        _track_run(
            args,
            code,
            duration_ms=int((time.monotonic() - started) * 1000),
            cache_hit=False,
            binary_bytes=_binary_size(build / name),
        )
        # boxed:begin
        if getattr(args, "report", None):
            _handle_run_report(args.report, build / name, source)
        # boxed:end
        return code
    finally:
        _rmtree_quietly(build)


# boxed:begin
def _handle_run_report(report_target: Any, binary: Path, source_path: Path) -> None:
    report_file = binary.parent / f"{binary.name}.report.json"
    if report_file.is_file():
        report_data = json.loads(report_file.read_text(encoding="utf-8"))
    else:
        ir_file = binary.parent / f"{binary.name}.ir.json"
        from pyscriptc import boxed as _boxed

        config = load_config(source_path)
        if ir_file.is_file():
            mod = json.loads(ir_file.read_text(encoding="utf-8"))
            plane_map = tget(mod, "fallback")
            if plane_map is None:
                all_names = [tacc(f, "name") for f in tget(mod, "functions", [])]
                plane_map = _boxed.plane_map([], [{"name": n} for n in dict.fromkeys(all_names)], tget(mod, "entry"))
            requires_lp = bool(
                tget(mod, "islandSource")
                or (plane_map and any(p == _boxed.ISLAND for p in tget(plane_map, "functions", {}).values()))
                or (plane_map and any(p == _boxed.ISLAND for p in tget(plane_map, "classes", {}).values()))
                or (plane_map and tget(plane_map, "moduleTopLevel") == _boxed.ISLAND)
                or config.island_imports()
            )
        else:
            plane_map = _boxed.plane_map([], [], None)
            requires_lp = bool(config.island_imports())
        report_data = {
            "target": str(source_path),
            "planeMap": plane_map,
            "fallback": plane_map,
            "requiresLibpython": requires_lp,
            "islandImports": list(config.island_imports()),
        }

    rendered = json.dumps(report_data, indent=2) + "\n"
    if isinstance(report_target, str):
        Path(report_target).write_text(rendered, encoding="utf-8")
    else:
        sys.stderr.write(rendered)


# boxed:end


def _dependency_fingerprint(source: Path) -> str:
    """The dependency inputs of a run-cache entry: manifests, locks and the cache lock.

    A source whose inputs cannot be selected (an ambiguity, a bad file) gets a
    fixed marker: the compile that follows reports the error when it matters.
    """
    from pyscriptc import deps, depsource

    try:
        selection = depsource.discover(source)
        found = depsource.fingerprint(selection)
        if selection.lock is None and selection.kind != depsource.KIND_NONE:
            cached = deps.spec_of(selection).lock_path
            if cached.is_file():
                found += ":" + deps.file_digest(cached.read_bytes())
        return found
    except (SpikeError, OSError):
        return "unselected"


def _run_key(args: argparse.Namespace) -> str:
    """The content-hash key of the binary `run` and `verify` share.

    Everything that changes the linked output is a part; argv and stdin do not
    change the binary, so they stay out. The source file's own name is a part
    too: sibling scripts in one directory share the content tree, so without it
    two different programs would claim the same cache entry.
    """
    source = Path(args.source)
    name: str = (source.resolve().name if source.is_dir() else source.stem) or "app"
    ffi_paths: list[str] = [str(p) for p in getattr(args, "ffi", None) or []]
    manifest_paths: list[Path] = load_config(source).ffi_manifests
    path_index: int = 0
    while path_index < len(manifest_paths):
        ffi_paths.append(str(manifest_paths[path_index]))
        path_index += 1
    return runcache.key_for(
        source,
        load_config(source).origin,
        [
            f"source={name}",
            f"program={args.program}",
            f"call={args.call}",
            f"args={args.args if args.call else ''}",
            f"driver={args.driver}",
            f"target={args.target}",
            f"linker={args.linker}",
            f"sanitize={args.sanitize}",
            f"debug_info={getattr(args, 'debug_info', False)}",
            f"skip_check={args.skip_check}",
            f"checker={args.checker}",
            f"ffi={','.join(ffi_paths)}",
            f"deps={_dependency_fingerprint(source)}",
            # boxed:begin
            f"fallback={getattr(args, 'fallback', None)}",
            f"island={getattr(args, 'island', False)}",
            f"strict={getattr(args, 'strict', False)}",
            f"embed_python={getattr(args, 'embed_python', None)}",
            f"island_engine={getattr(args, 'island_engine', None)}",
            # boxed:end
        ],
    )


def _binary_size(binary: Path) -> int | None:
    """Size of the linked binary in bytes, or None when it is missing."""
    try:
        return binary.stat().st_size
    except OSError:
        return None


def _track_run(
    args: argparse.Namespace,
    code: int,
    *,
    duration_ms: int,
    cache_hit: bool,
    binary_bytes: int | None = None,
) -> None:
    """Send the `run.finished` event: outcome, duration, toolchain flags, binary size only."""
    telemetry.track(
        "run.finished",
        telemetry.run_properties(
            duration_ms=duration_ms,
            exit_code=code,
            cache_hit=cache_hit,
            binary_bytes=binary_bytes,
            driver=args.driver,
            target=args.target,
            skip_check=bool(args.skip_check),
        ),
    )


def _build_for_run(args: argparse.Namespace, output: Path) -> int:
    _load_compiler()
    compile_args = argparse.Namespace(
        source=args.source,
        program=args.program,
        emit="bin",
        out_dir=None,
        output=str(output),
        call=args.call,
        args=args.args,
        run=False,
        # boxed:begin
        internal_build=True,
        fallback=getattr(args, "fallback", None),
        island=getattr(args, "island", False),
        strict=getattr(args, "strict", False),
        embed_python=getattr(args, "embed_python", None),
        island_engine=getattr(args, "island_engine", None),
        allow_host_libpython=getattr(args, "allow_host_libpython", False),
        # boxed:end
        driver=args.driver,
        target=args.target,
        linker=args.linker,
        sanitize=args.sanitize,
        debug_info=getattr(args, "debug_info", False),
        print_what=None,
        skip_check=args.skip_check,
        checker=args.checker,
        debug=None,
        debug_dir=None,
        run_argv=[],
    )
    compile_args.ffi = [*getattr(args, "ffi", [])]
    compile_args.allow_read = [*getattr(args, "allow_read", [])]
    compile_args.allow_write = [*getattr(args, "allow_write", [])]
    compile_args.allow_net = [*getattr(args, "allow_net", [])]
    compile_args.deny_exec = getattr(args, "deny_exec", False)
    compile_args.ffi.extend(str(p) for p in load_config(Path(args.source)).ffi_manifests)
    # compile prints the binary path on success; keep stdout clean for the program
    real_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        from pyscriptc import cli as _cli_pkg

        code: int = _cli_pkg.compile_cmd(compile_args)
        # boxed:begin
        # A bundle-resolved compile writes a relocatable directory at the
        # output path, not the single file the run cache and verify exec.
        if code == 0 and output.is_dir():
            raise IRError(
                "the embed mode resolved to bundle and the compile wrote a relocatable "
                "directory, which does not fit the run cache; use `pyscriptc compile "
                "--embed-python=bundle -o OUT/name` and run OUT/name/bin/name"
            )
        # boxed:end
        return code
    finally:
        sys.stdout = real_stdout


def _run_environment(source_path: Path) -> dict[str, str]:
    env: dict[str, str] = dict(os.environ)
    prog_dir: str = str((source_path if source_path.is_dir() else source_path.parent).resolve())
    env.setdefault("PYSC_PROGRAM_DIR", prog_dir)
    if not thas(env, "VIRTUAL_ENV") and sys.prefix != sys.base_prefix:
        tset(env, "VIRTUAL_ENV", sys.prefix)
    return env


def _exec_binary(binary: Path, argv: list[str], env: dict[str, str] | None = None) -> int:
    completed: subprocess.CompletedProcess = subprocess.run([str(binary.absolute()), *argv], env=env)
    code: int = 128 + (-completed.returncode) if completed.returncode < 0 else completed.returncode
    log.info("run.exit", binary=str(binary), code=code)
    return code


def prove_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc prove FILE...`: bounded contract verification over the mir.

    Discharges requires/ensures/assert contracts statically through Z3
    bitvectors - exact i64 semantics including checked-arithmetic crashes -
    and prints one verdict per function: verified, counterexample (with
    concrete inputs), incomplete, or unsupported. z3 is an optional
    dependency of exactly this command.
    """
    try:
        from pyscriptc import verifytool
    except ImportError as exc:
        if "z3" in str(exc):
            print(
                "pyscriptc prove needs the z3-solver package: pip install z3-solver "
                "(it is an optional dependency of the verification lane only)",
                file=sys.stderr,
            )
            return 2
        raise
    return verifytool.prove_files(list(args.source), bound=args.bound)


def verify_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc verify FILE`: run under the CPython 3.14 oracle and natively, then diff.

    A differential smoke test, not a proof: it covers the paths the argv and
    stdin exercised. Exit 0 when every check matches, 1 on a divergence, 3 when
    the compiler refuses the program under --strict, 4 when no pinned oracle is
    available.
    """
    _load_compiler()
    started = time.monotonic()
    _apply_env_defaults(args)
    source: Path = Path(args.source)
    if not source.exists():
        raise IRError(f"source not found: {source}")
    if not source.is_file():
        raise IRError("verify takes one file; run it per file, or `pyscriptc coverage DIR` for a package tree")
    if not (args.timeout > 0):
        raise IRError("--timeout must be a positive number of seconds")
    if args.input is not None and not Path(args.input).exists():
        raise IRError(f"--input file not found: {args.input}")
    stdin: bytes = Path(args.input).read_bytes() if args.input is not None else b""
    oracle = verify.find_oracle(oracle_version=getattr(args, "oracle_version", None))
    call_args: list[Any] = _parse_args(args.args) if args.call else []
    name: str = source.stem or "app"
    key = _run_key(args)
    with tempfile.TemporaryDirectory(prefix="pyscriptc-verify-") as scratch_name:
        scratch = Path(scratch_name)
        compile_started = time.monotonic()
        binary, cache_hit, code, compile_log = _verify_binary(args, name, key, scratch)
        compile_ms = int((time.monotonic() - compile_started) * 1000)
        if code != 0:
            failure = verify.failure_receipt(str(source), oracle, code, compile_log, timeout_seconds=args.timeout)
            print(json.dumps(failure, indent=2) if args.json else verify.render_failure(failure))
            log.info("verify.refused", source=str(source), exit_code=code)
            return code
        resolved = source.resolve()
        receipt = verify.measure(
            resolved,
            oracle,
            binary,
            argv=list(args.run_argv),
            stdin=stdin,
            stdin_path=args.input,
            call=args.call,
            call_args=call_args,
            timeout=args.timeout,
            scratch=scratch,
            cache_hit=cache_hit,
            compile_ms=compile_ms,
            started=started,
        )
    print(json.dumps(receipt.as_dict(), indent=2) if args.json else verify.render_text(receipt))
    log.info("verify.finished", source=str(source), match=receipt.match, cache_hit=cache_hit)
    telemetry.track(
        "verify.finished",
        {
            "duration_ms": receipt.duration_ms,
            "compile_ms": compile_ms,
            "match": receipt.match,
            "cache_hit": cache_hit,
            "check_count": len(receipt.checks),
            "diverged": [tacc(check, "name") for check in receipt.checks if not tacc(check, "match")],
            "call": args.call is not None,
            "timeout": args.timeout,
        },
    )
    return 0 if receipt.match else 1


def _engine_capability_note(section: dict[str, Any]) -> str:
    """One-line engine capability note for the assess text report."""
    missing = tacc(tacc(section, "stdlib"), "missing")
    return (
        f"engine: {tacc(section, 'name')} {tacc(section, 'version')} "
        f"(python {tacc(section, 'languageLevel')}, platform {tacc(section, 'platform')}, "
        f"stdlib {len(tacc(tacc(section, 'stdlib'), 'available'))} available, {len(missing)} missing)"
    )


def _assess_manifest(args: argparse.Namespace, source: Path, report: dict[str, Any]) -> dict[str, Any] | None:
    """The engine capability section of `assess` (issue #669).

    Reports against the selected island engine when it carries a manifest;
    without an engine the report keeps its native-lane shape. A broken
    manifest warns and falls back to native-only instead of failing the run.
    """
    from pyscriptc import engine_manifest

    engine = getattr(args, "island_engine", None)
    if not engine:
        try:
            engine = load_config(source).island_engine()
        except Exception:
            engine = None
    if not engine or engine == "cpython":
        return None
    try:
        descriptor = island_engine.resolve(engine)
    except island_engine.EngineError as exc:
        print(f"warning: {exc}", file=sys.stderr)
        return None
    manifest_ref = descriptor.manifest
    if not isinstance(manifest_ref, str) or not manifest_ref.strip():
        return None
    manifest_path = Path(manifest_ref)
    if not manifest_path.is_absolute() and descriptor.path is not None:
        manifest_path = descriptor.path.parent / manifest_path
    try:
        manifest = engine_manifest.load_manifest_file(manifest_path)
    except engine_manifest.ManifestError as exc:
        print(f"warning: {exc}", file=sys.stderr)
        return None
    section: dict[str, Any] = {
        "name": manifest.name,
        "version": manifest.version,
        "languageLevel": manifest.language_level,
        "platform": manifest.platform,
        "stdlib": {
            "available": list(manifest.stdlib_available),
            "missing": list(manifest.stdlib_missing),
        },
        "features": dict(manifest.features),
        "stdlibStatus": {},
    }
    # Per import root the report already classified: available, missing or
    # unknown (third party is not the stdlib manifest's call).
    seen: dict[str, str] = {}
    for item in tacc(report, "imports"):
        name = tget(item, "name") if isinstance(item, dict) else None
        if isinstance(name, str) and name:
            seen[name.split(".")[0]] = manifest.stdlib_status(name.split(".")[0])
    tset(section, "stdlibStatus", seen)
    return section


def assess_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc assess PATH`: throw pyscriptc at any script, library or app."""
    _load_compiler()
    _apply_env_defaults(args)
    source = Path(args.source)
    if not source.exists():
        raise IRError(f"source not found: {source}")
    call_args: list[Any] = _parse_args(args.args) if args.call else []
    report: dict[str, Any] = assess.assess(
        source,
        bench=args.bench,
        verify_diff=args.verify,
        run_argv=args.run_argv,
        stdin_path=args.input,
        call=args.call,
        call_args=call_args,
        timeout=args.timeout,
        compile_args=args,
        exclude=frozenset((source / item).resolve() for item in (args.exclude or ())) or None,
    )
    engine_section = _assess_manifest(args, source, report)
    if engine_section is not None:
        tset(report, "engine", engine_section)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        text = assess.render_text(report, show_all=args.all)
        if engine_section is not None:
            text = text + "\n" + _engine_capability_note(engine_section)
        print(text)

    if args.verify and tget(report, "verify"):
        for rec in tacc(report, "verify"):
            if tget(rec, "match") is False or thas(rec, "error"):
                return 1
    return 0


def _verify_binary(args: argparse.Namespace, name: str, key: str, scratch: Path) -> tuple[Path, bool, int, str]:
    """The binary to verify, its cache state, and the compile's exit code and log.

    The build goes through `_build_for_run`, so verify compiles exactly what
    `run` compiles and shares its content-hash cache. The compiler's own stderr
    is captured: a fence report belongs in the receipt, not above it.
    """
    use_cache: bool = runcache.enabled() and not args.no_cache
    cached: Path = runcache.binary_path(key, name)
    if use_cache and cached.is_file():
        log.info("verify.cache_hit", key=key, binary=str(cached))
        return cached, True, 0, ""
    build = scratch / "build"
    build.mkdir(parents=True, exist_ok=True)
    output = io.StringIO()
    try:
        with contextlib.redirect_stderr(output):
            code: int = _build_for_run(args, build / name)
    except BaseException:
        sys.stderr.write(output.getvalue())
        raise
    if code != 0:
        return build / name, False, code, output.getvalue()
    if not use_cache:
        return build / name, False, 0, output.getvalue()
    # as in `run_cmd`: the compile may have written the dependency cache lock
    cached = runcache.binary_path(_run_key(args), name)
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        os.replace(str(build), str(cached.parent))
    except OSError:
        # another store owns the entry (or left a partial one); a fresh build
        # in the scratch directory is still a valid binary to verify
        log.info("verify.cache_store_skipped", key=key)
        if cached.is_file():
            return cached, False, 0, output.getvalue()
        return build / name, False, 0, output.getvalue()
    return cached, False, 0, output.getvalue()


def build_cmd(args: argparse.Namespace) -> int:
    """`pyscriptc build [file|dir]`: a file compiles single through the compile
    pipeline; a directory builds one binary per [project.scripts] entry point
    (issue #2280 positional polymorphism)."""

    from pyscriptc import project

    started = time.monotonic()
    _apply_env_defaults(args)
    positional = Path(str(args.directory))
    program_mode = bool(getattr(args, "program", False))
    project_shaped = positional.is_dir() and (positional / "pyproject.toml").exists()
    single_module = (
        program_mode
        or positional.is_file()
        or (positional.is_dir() and not project_shaped)
        or (not positional.is_dir() and positional.suffix == ".py")
    )
    if single_module:
        # the compile pipeline takes the positional under the attribute the
        # compile parser spells. The polymorphism test: a file compiles
        # single; a directory carrying a pyproject.toml of its own builds the
        # project's scripts; any other directory is the package compilation
        # the compile spelling always meant (multi-module, no project table).
        # --program forces the pipeline route for a directory either way.
        args.source = str(positional)
        _load_compiler()
        return compile_cmd(args)
    if args.target is not None and args.driver != "zig":
        raise IRError("--target requires --driver zig (bundled sysroot per target)")
    directory: Path = Path(args.directory)
    pyproject: Path = project.discover_pyproject(directory)
    scripts: dict[str, str] = entry_points(pyproject)
    if not scripts:
        print(f"{pyproject}: no [project.scripts] table, nothing to build", file=sys.stderr)
        return 1
    names: list[str] = sorted([key for key in scripts]) if args.script is None else [args.script]
    for name in names:
        if name not in scripts:
            known = ", ".join(sorted([key for key in scripts]))
            print(f"{pyproject}: no console script {name!r} (known: {known})", file=sys.stderr)
            return 2
    out_dir: Path = Path(args.out_dir) if args.out_dir else pyproject.parent / "build"
    out_dir.mkdir(parents=True, exist_ok=True)
    built: list[Path] = []
    for name in names:
        module, attr = scripts[name].split(":")
        # One pipeline (issue #1467): a console script compiles through the
        # same `_compile_cmd` a direct compile takes — config and dependency
        # context from the pyproject's tree, import lanes, FFI, island
        # routing, embed/bundle packaging and reports included. project.py
        # contributes only the `module:attr` contract and the tree root; the
        # script spec rides `project_script` to the lowering seam.
        compile_args = argparse.Namespace(
            source=str(project.tree_root(pyproject, module)),
            program=True,
            project_script={
                "pyproject": pyproject,
                "name": name,
                "module": module,
                "attr": attr,
            },
            emit="bin",
            out_dir=None,
            output=str(out_dir / name),
            call=None,
            args="[]",
            run=False,
            run_argv=[],
            # A built artifact ships, so the libpython audit applies as it
            # does on `compile --emit bin` (run's internal builds skip it).
            internal_build=False,
            fallback=getattr(args, "fallback", None),
            island=getattr(args, "island", False),
            force_island=getattr(args, "force_island", False),
            strict=getattr(args, "strict", False),
            embed_python=getattr(args, "embed_python", None),
            island_engine=getattr(args, "island_engine", None),
            allow_host_libpython=getattr(args, "allow_host_libpython", False),
            embed_stdlib=getattr(args, "embed_stdlib", None),
            embed_headers=getattr(args, "embed_headers", False),
            strip_runtime=getattr(args, "strip_runtime", False),
            bundle_exclude=getattr(args, "bundle_exclude", None),
            onefile=getattr(args, "onefile", False),
            driver=args.driver,
            target=args.target,
            linker=args.linker,
            sanitize=getattr(args, "sanitize", None),
            debug_info=getattr(args, "debug_info", False),
            print_what=None,
            skip_check=args.skip_check,
            checker=args.checker,
            bridge=getattr(args, "bridge", None),
            specializations=False,
            debug=getattr(args, "debug", None),
            debug_dir=getattr(args, "debug_dir", None),
            timings=getattr(args, "timings", False),
            ffi=list(getattr(args, "ffi", None) or []),
        )
        code: int = compile_cmd(compile_args)
        if code != 0:
            return code
        built.append(out_dir / name)
    log.info(
        "build.finished",
        scripts=len(built),
        out_dir=str(out_dir),
        ms=int((time.monotonic() - started) * 1000),
    )
    return 0


def check_cmd(args: argparse.Namespace) -> int:
    """The check command (#2279): compile diagnostics without artifact or
    execution. The namespace is the compile parser's own shape; the command
    forces the no-artifact posture and lets the pipeline run to the verdict
    seam, where it exits before emission."""
    args.check_only = True
    args.run = False
    args.emit = "bin"
    # Nothing the pipeline writes may survive: the verdict is the output.
    # A caller that pre-sets the output (the SDK, reading the report sidecar
    # back) keeps it; the command line never does, so the tempdir it is.
    if getattr(args, "output", None) in (None, ""):
        args.output = str(Path(tempfile.mkdtemp(prefix="pysc-check-")) / "check-out")
    return compile_cmd(args)


def compile_cmd(args: argparse.Namespace) -> int:
    _load_compiler()
    started = time.monotonic()
    implicit_emit = getattr(args, "emit", None) is None
    if implicit_emit:
        args.emit = "llvm"
    args.emit_implicit = implicit_emit
    _compile_env_defaults(args)
    if getattr(args, "delegate", None):
        delegated = delegate_compile(args, Path(args.source))
        if delegated is not None:
            return delegated
    fence_families: dict[str, Any] = {}
    fence_codes: dict[str, Any] = {}
    state: dict[str, Any] = {}
    tset(state, "outcome", None)
    tset(state, "stage", "lower")
    tset(state, "fence_count", 0)
    tset(state, "binary_bytes", None)
    tset(state, "fence_families", fence_families)
    tset(state, "fence_codes", fence_codes)
    try:
        return _compile_cmd(args, state)
    except BaseException as exc:
        outcome: str | None = tacc(state, "outcome")
        if outcome is None:
            tset(state, "outcome", _compile_outcome(exc, tacc(state, "stage")))
        raise
    finally:
        telemetry.track(
            "compile.finished",
            telemetry.compile_properties(
                duration_ms=int((time.monotonic() - started) * 1000),
                outcome=tacc(state, "outcome") or "ok",
                fence_count=tacc(state, "fence_count"),
                fence_families=tacc(state, "fence_families"),
                fence_codes=tacc(state, "fence_codes"),
                binary_bytes=tacc(state, "binary_bytes"),
                checker=None if args.skip_check else args.checker,
                emit=args.emit,
                driver=args.driver,
                skip_check=bool(args.skip_check),
            ),
        )


def _resolve_default_driver(target: str | None = None, sanitize: list[str] | None = None) -> str | None:
    """Resolve the default C driver when not explicitly specified via --driver or PYSC_CC.

    Rules:
    - If target is set (or targets Windows) -> prefer zig.
    - If sys.platform == "win32" -> prefer zig.
    - If a sanitizer is requested -> prefer clang: `zig cc` compiles with
      `-fsanitize=` but ships no linkable sanitizer runtime, so the link
      fails with `undefined symbol: __asan_init`.
    - If a runnable `zig` is found on PATH -> prefer zig. A broken candidate
      (a version-manager shim with no version configured) is probed and
      skipped, so a working clang is used instead (issue #1443).
    - If the `ziglang` wheel is importable, its zig counts too (the wheel
      ships the binary; the shim puts it on PATH for the run), so a
      wheel-only install prefers zig.
    - Otherwise, fall back to clang on macOS/Linux if found on PATH.
    - If neither is found, return None.
    """
    if target is not None or sys.platform == "win32":
        return "zig"
    if sanitize:
        if shutil.which("clang") is not None:
            return "clang"
        return None
    zig_path = shutil.which("zig")
    if zig_path is not None:
        return "zig" if _zig_usable(zig_path) else _clang_or_none()
    from pyscriptc import zigshim as _zigshim

    resolved = _zigshim.resolve_zig()
    if resolved is not None and _zigshim.probe_zig(resolved):
        return "zig"
    return _clang_or_none()


def _zig_usable(path: str) -> bool:
    """True when the `zig` on PATH actually runs (`zig version` exits 0).

    A broken shim (mise, asdf, nvm-style managers with no version configured)
    exits non-zero and prints its own error text. Picking it would kill the
    compile with another tool's error message, so the candidate is probed and
    a broken one is reported on stderr before the resolution falls back to
    clang (issue #1443).
    """

    from pyscriptc import zigshim as _zigshim

    version = _zigshim.zig_version(path)
    if version is not None and _zigshim.supported_zig_version(version):
        return True
    if version is None:
        detail = "does not run"
    else:
        detail = f"is version {version}, outside the supported range {_zigshim.SUPPORTED_ZIG_RANGE}"
    print(
        f"pyscriptc: the zig on PATH ({path}) {detail}; falling back to clang. "
        "Run `pyscriptc doctor` for the toolchain view.",
        file=sys.stderr,
    )
    return False


def _clang_or_none() -> str | None:
    """The clang driver when it is on PATH, else None."""
    return "clang" if shutil.which("clang") is not None else None


def _note_module_names(span_file: str | None, source_path: Path) -> set[str]:
    """The module names a note's span file answers to (issue #2233): the
    file stem always, plus the dotted path under the compile root when the
    file lives in the compile's own tree. A note with no file attribution
    belongs to the module being compiled - the top-level units are the
    compile root's."""
    main_stem = source_path.stem if source_path.is_file() else source_path.resolve().name
    if not span_file:
        return {main_stem}
    path = Path(span_file)
    names = {path.stem}
    root = source_path if source_path.is_dir() else source_path.parent
    try:
        relative = path.resolve().relative_to(root.resolve())
        dotted = ".".join(relative.with_suffix("").parts)
        if dotted:
            names.add(dotted)
            if source_path.is_dir():
                names.add(f"{source_path.resolve().name}.{dotted}")
    except ValueError:
        pass
    return names


def _apply_env_defaults(args: argparse.Namespace) -> None:
    """Fill unset toolchain flags from PYSC_CC / PYSC_LINKER / PYSC_TARGET; explicit flags win."""
    strict_modules_given: bool = bool(str(getattr(args, "strict_modules", "") or "").strip())
    if getattr(args, "strict", None) is None:
        # Issue #2231: PYSC_STRICT is the ambient spelling of --strict, the
        # PYTHONWARNINGS-shaped knob: one setting covers every compile in
        # the environment, and an explicit --strict/--no-strict wins. An
        # explicit --strict-modules wins the same way (issue #2233): the
        # granular flag is the explicit choice, the ambient global yields.
        args.strict = tget(os.environ, "PYSC_STRICT", "") not in ("", "0", "false", "no") and not strict_modules_given
    if getattr(args, "strict", False) and strict_modules_given:
        raise IRError("--strict and --strict-modules exclude each other: the first is global, the second granular")
    for attr, var in (("driver", "PYSC_CC"), ("linker", "PYSC_LINKER")):
        if getattr(args, attr) is None:
            value = os.environ.get(var) or None
            if value is not None and value not in ("clang", "zig"):
                raise IRError(f"{var} must be clang or zig, got {value!r}")
            setattr(args, attr, value)
    if args.target is None:
        args.target = tget(os.environ, "PYSC_TARGET") or None
    if getattr(args, "sanitize", None) is None:
        args.sanitize = tget(os.environ, "PYSC_SANITIZE") or None
    if args.driver is None:
        args.driver = _resolve_default_driver(args.target, _sanitize_list(args.sanitize))
    if not getattr(args, "debug_info", False):
        args.debug_info = tget(os.environ, "PYSC_DEBUG_INFO", "") not in ("", "0", "false", "no")
    # Issue #2369: `--embed-python host` IS the deliberate acceptance of the
    # host libpython link, so it implies what `--allow-host-libpython` used
    # to spell. The implication lands here, after the config merge, so the
    # `[tool.pyscriptc.island] embed` key resolves the same way.
    if getattr(args, "embed_python", None) == "host" and hasattr(args, "allow_host_libpython"):
        args.allow_host_libpython = True


def _compile_env_defaults(args: argparse.Namespace) -> None:
    """The compile-time flag defaults: env first, then the mode-specific ones.

    `--emit lib` compiles through clang with an explicit sysroot (Xcode SDK
    or NDK); zig bundles neither bionic nor the Apple SDKs, so the library
    mode defaults the driver to clang. An explicit `--driver zig` is left in
    place so `build_library` refuses it with the message that says why.
    """
    explicit_driver: bool = args.driver is not None
    _apply_env_defaults(args)
    if args.emit == "lib" and not explicit_driver and is_mobile_target(args.target):
        args.driver = "clang"
        args.linker = "clang"


def _sanitize_list(value: str | None) -> list[str]:
    """Split a `--sanitize` list into names, rejecting empty or malformed entries."""
    if not value:
        return []
    names = [part.strip() for part in value.split(",")]
    if any(not name for name in names):
        raise IRError(f"--sanitize needs a comma separated list of sanitizer names, got {value!r}")
    seen: list[str] = []
    for name in names:
        if name not in seen:
            seen.append(name)
    return seen


def _require_sanitize(args: argparse.Namespace) -> list[str]:
    """Resolve `--sanitize` and refuse the combinations that cannot honor it."""
    names: list[str] = _sanitize_list(getattr(args, "sanitize", None))
    if not names:
        return []
    if args.emit not in ("bin", "binding", "ext"):
        raise IRError(
            "--sanitize needs a linked binary or shared library, "
            f"so it works with --emit bin/binding/ext only (got --emit {args.emit})"
        )
    if args.target is not None:
        raise IRError("--sanitize cannot cross-compile: the sanitizer runtime must match the host")
    return names


def _require_debug_info(args: argparse.Namespace) -> bool:
    """Resolve `--debug-info` and refuse the combinations that cannot honor it.

    The DWARF metadata lands in the emitted LLVM, so every emit mode can
    carry it. A cross-compiled binary would need the DWARF of the target
    toolchain, which the host `cc` does not produce, so that is refused.
    """
    if not getattr(args, "debug_info", False):
        return False
    if args.target is not None:
        raise IRError("--debug-info cannot cross-compile: the debug info must match the target toolchain")
    return True


def _library_dir(args: argparse.Namespace, source: Path) -> Path:
    """The directory a library build writes into.

    `-o DIR` names the directory; without it the build lands in
    `<stem>lib` beside the source (or under --out-dir), so it never
    collides with the `--emit bin` artifact of the same stem.
    """
    if args.output:
        return Path(args.output)
    base: Path = (Path(args.out_dir) / source.stem) if args.out_dir else source.with_suffix("")
    return base.with_name(base.name + "lib")


def _require_mobile_refusals(args: argparse.Namespace) -> None:
    """Refuse the mobile-target shapes that have no meaning before any work runs.

    An executable build on a mobile triple is the main one: a phone app links
    a static library, not a standalone binary, so `--emit bin` (and `--run`,
    which implies it) points at `--emit lib` with the stable PS4101 code.
    `--emit lib` works on desktop triples too since the libpyscriptc lane
    (issue #2368): the archive plus the generated header is the consumer
    story there.
    """
    if not is_mobile_target(args.target):
        return
    if args.emit == "bin" or args.run:
        raise MobileRefusal(
            f"{args.target} has no executable build: a mobile app links a static library. Use --emit lib."
        )


def _toolchain_hint() -> str:
    """The missing-zig hint, shaped to this install.

    A uv/pipx tool install cannot be fixed with a `pip install` into the
    ambient interpreter (it lands somewhere the tool never sees), so the
    hint leads with the reinstall command for that shape instead of the
    generic `pip install ziglang` first suggestion (issue #1291,
    `.agents/docs/design/self-contained-install.md`).
    """
    from pyscriptc.doctor import install_shape

    return zigshim.install_hint(install_shape())


def _require_toolchain(args: argparse.Namespace) -> None:
    """Fail before any work when the requested output needs a C driver that is not on PATH."""
    _load_compiler()
    if getattr(args, "check_only", False):
        # check never emits: the verdict is a property of the program, not of
        # the host's toolchain (issue #2279).
        return
    if not (args.run or args.emit in ("asm", "obj", "bin", "lib", "binding", "ext")):
        return
    if args.emit == "lib":
        # The library mode resolves its own toolchain (the Xcode SDK clang or
        # the NDK clang), and the resolution errors name what is missing.
        return
    driver: str | None = args.driver
    if driver is None:
        # A wheel-only install (`pip install ziglang`) has no `zig` on PATH, so
        # default selection found nothing; the shim is the last resort.
        zigshim.ensure_on_path()
        zig_path = shutil.which("zig")
        if zig_path is not None and _zig_usable(zig_path):
            args.driver = "zig"
            return
        if shutil.which("clang") is not None:
            args.driver = "clang"
            return
        raise IRError(
            "no C toolchain found on PATH (neither zig nor clang), and compiling to a binary needs a C toolchain. "
            f"{_toolchain_hint()}, or clang (xcode-select --install, apt install clang, ...). "
            "Run `pyscriptc doctor` to see what was found and the README for install commands. "
            "`--emit ir` and `--emit llvm` need no toolchain."
        )
    if driver == "zig":
        # `pip install ziglang` alone satisfies this: the wheel ships the zig
        # binary but only exposes `python-zig`, so pyscriptc installs a `zig`
        # PATH shim pointing at `python -m ziglang`. A stale shim (its venv
        # is gone) is not trusted and gets rebuilt or rejected here.
        zigshim.ensure_on_path()
    if shutil.which(driver) is None:
        hint: str = (
            _toolchain_hint()
            if driver == "zig"
            else ("install clang (xcode-select --install, apt install clang, ...) or pick zig with --driver zig")
        )
        raise IRError(
            f"{driver} not found on PATH, and compiling to a binary needs a C toolchain "
            f"(clang or zig; select with --driver or PYSC_CC). {hint} "
            f"Run `pyscriptc doctor` to see what was found. "
            f"`--emit ir` and `--emit llvm` need no toolchain."
        )
    if driver == "zig":
        zig_path = shutil.which("zig")
        if zig_path is not None:
            version = zigshim.zig_version(zig_path)
            if version is None:
                raise IRError(
                    f"the zig on PATH ({zig_path}) does not run, and --driver zig requires a working zig. "
                    f"{_toolchain_hint()} Run `pyscriptc doctor` to see what was found, or use --driver clang."
                )
            if not zigshim.supported_zig_version(version):
                raise IRError(
                    f"the zig on PATH ({zig_path}) is version {version}; pyscriptc requires zig "
                    f"{zigshim.SUPPORTED_ZIG_RANGE} for `zig cc` links. Install a supported zig or use --driver clang. "
                    "See packaging/TOOLCHAIN.md."
                )


def _require_island_engine(args: argparse.Namespace) -> island_engine.EngineDescriptor | None:
    """Resolve `--island-engine` (or the config key) to a validated descriptor.

    None when no engine was requested: the default path is unchanged and the
    built-in embedded-CPython engine stays in place. The selection is inert
    in this slice (issue #666): it is validated and recorded in the debug
    summary, no lowering or link behavior changes.
    """
    # boxed:begin
    selection = getattr(args, "island_engine", None)
    if not selection:
        return None
    try:
        return island_engine.resolve(selection)
    except island_engine.EngineError as exc:
        raise IRError(str(exc)) from exc
    # boxed:end


# boxed:begin
def _require_engine_level(
    engine: island_engine.EngineDescriptor | None, source_path: Path
) -> engine_gate.LanguageLevel | None:
    """The engine's language level, with the gate applied to the program.

    The level comes from the engine's capability manifest (its `manifest`
    key, resolved against the descriptor's directory). A manifest that
    fails to parse warns on stderr and leaves the gate open, the same
    degradation the `imports` and `assess` consumers apply. With the gate
    closed the sources are parsed at the compiler's level, exactly as
    before.
    """
    if engine is None or engine.manifest is None:
        return None
    from pyscriptc import engine_manifest

    manifest_path = Path(engine.manifest)
    if not manifest_path.is_absolute() and engine.path is not None:
        manifest_path = engine.path.parent / manifest_path
    try:
        manifest = engine_manifest.load_manifest_file(manifest_path)
    except engine_manifest.ManifestError as exc:
        print(f"warning: {exc}", file=sys.stderr)
        return None
    level = engine_gate.engine_level(engine, manifest)
    if level is None:
        return None
    if source_path.is_file():
        sources: list[Path] = [source_path]
    elif source_path.is_dir():
        sources = sorted(source_path.rglob("*.py"))
    else:
        return None
    for path in sources:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        try:
            engine_gate.check_source(text, level, path=path, filename=str(path))
        except engine_gate.GateError as exc:
            raise IRError(f"{exc.path}:{exc.line}: {exc.message}") from exc
    return level


# boxed:end


def _load_ffi(args: argparse.Namespace, config: Config) -> list[FfiManifest]:
    """The `--ffi` manifests of this compile, CLI first then the config file.

    The manifests are validated before lowering starts, so a bad pin or a
    duplicate module claim fails with its `PS4xxx` code and exit 1 (the
    `SpikeError` handler) instead of a link error later. A manifest that
    declares a `[[source]]` unit that is not on disk is refused here too:
    the compiler must not start a build that cannot finish.
    """
    paths: list[Path] = []
    seen: set[Path] = set()
    for item in [*(getattr(args, "ffi", None) or []), *config.ffi_manifests]:
        path = Path(item).expanduser().resolve()
        if path in seen:
            continue
        seen.add(path)
        paths.append(path)
    if not paths:
        return []
    manifests: list[FfiManifest] = load_manifests(paths)
    trusted: dict[str, str] = {}
    for item in config.trusted_backends:
        capability, _, digest = item.partition("=")
        tset(trusted, capability, digest)
    for manifest in manifests:
        _require_manifest_units(manifest)
        backend = manifest.backend
        if backend is None or is_curated_backend_manifest(manifest):
            continue
        digest = hashlib.sha256(manifest.path.read_bytes()).hexdigest()
        if trusted.get(backend.capability) != digest:
            raise FfiManifestError(
                "PS4018",
                "custom backend capability "
                f'{backend.capability} requires trusted-backends = ["{backend.capability}={digest}"] '
                "in the project config",
                path=manifest.path,
            )
    return manifests


def _require_manifest_units(manifest: FfiManifest) -> None:
    """Refuse a manifest whose declared unit is missing, before the build starts.

    The linker checks the same paths, but the manifest is what names the
    file, so the error points at the manifest and not at a cc invocation.
    """
    for unit in manifest.unit_paths():
        if not unit.exists():
            raise FfiManifestError(
                "PS4009",
                f"the manifest declares the unit {unit}, which does not exist",
                path=manifest.path,
            )


def _manifest_stub_roots(manifests: list[FfiManifest]) -> list[Path]:
    """The directories the checker searches for a manifest module's stub.

    An adapter ships its surface as a `.pyi` beside the manifest (the
    sqlite adapter's `pyscriptc_sqlite.pyi`). The checker has to find it,
    or the import is a false `missing-import` (issue #66). The root is the
    directory that holds the stub file, not the manifest's own directory:
    a manifest may sit in the adapter's root while the stub sits in a
    subdirectory.
    """
    roots: list[Path] = []
    for manifest in manifests:
        # Absolute: the checker runs with its own working directory, so a
        # relative root would resolve against the wrong place.
        base: Path = manifest.path.parent.resolve()
        roots.append(base)
        # The claimed name and the aliases each carry a stub (issue #1343):
        # the sqlite adapter ships `sqlite3.pyi` and `pyscriptc_sqlite.pyi`,
        # and the checker has to find the one the program spells.
        for name in [manifest.module, *manifest.aliases]:
            module = name.replace(".", "/")
            for candidate in (base / f"{module}.pyi", base / module / "__init__.pyi"):
                if candidate.is_file():
                    roots.append(candidate.parent)
                    break
    return roots


def _check_overlap_disabled() -> bool:
    return tget(os.environ, "PYSC_NO_CHECK_OVERLAP", "") in ("1", "true", "yes")


def _bundle_artifact_manifest(source_path: Path, dep_roots: list[str], excluded_roots: list[str]) -> Any:
    """The locked wheels a bundle stages for this host's runtime target (issue #1462).

    Resolution reuses the cached lock the compile's deps report produced;
    the manifest selects exactly the wheels the bundle runtime accepts,
    the staged payload narrows to the transitive closure the program's
    import roots need (a root matches a wheel by its verified import names
    as well as its distribution spelling, so `yaml` stages `PyYAML`), and
    `--bundle-exclude` drops the roots the host still supplies.
    """
    from pyscriptc import bundleartifacts, bundlestaging, bundletarget

    resolution = deps.resolve(deps.load_spec(source_path))
    target = bundletarget.target_from_lock(embed.read_lock(), embed.host_platform())
    manifest = bundleartifacts.resolve_manifest(resolution.lock_text, target, deps.cache_root())
    staged = bundlestaging.select_artifacts(manifest, dep_roots, deps.cache_root())
    return bundlestaging.exclude_artifacts(staged, excluded_roots)


def _compile_cmd(args: argparse.Namespace, state: dict[str, Any]) -> int:
    try:
        dbg = resolve(args.debug, args.debug_dir, getattr(args, "timings", False))
    except ValueError as exc:
        raise IRError(str(exc)) from exc
    if dbg is None:
        dbg = Debug(set(), None)
    source_path = Path(args.source)
    if args.print_what == "diagnostics":
        report = build_report(source_path)
        print(json.dumps(report, indent=2))
        return 3 if tacc(report, "fences") else 0
    # The mobile refusal is a property of the request, not of the host: it
    # fires before the toolchain check, so a mobile triple reports PS4101
    # even on a machine without zig or clang. The extension cross-compile
    # refusal follows the same rule: a property of the request, reported
    # before the host's toolchain is even probed.
    _require_mobile_refusals(args)
    if args.emit == "ext" and args.target is not None:
        raise IRError(
            "--emit ext builds for the importing interpreter on this host; "
            "cross-compiled extension modules are not supported yet (drop --target)"
        )
    _require_toolchain(args)
    sanitize = _require_sanitize(args)
    debug_info = _require_debug_info(args)
    config = load_config(source_path)
    for note in apply_to_args(config, args):
        print(note, file=sys.stderr)
    engine = _require_island_engine(args)
    if engine is not None:
        dbg.engine_info = engine.as_summary()
    # boxed:begin
    # The engine language gate (issue #668): an engine with a capability
    # manifest declares the language level it implements (PyPy 3.11), and a
    # program that uses syntax that level does not have is refused before
    # lowering, with a coded diagnostic. The gate is closed only when an
    # engine with a manifest was selected: the default path parses exactly
    # as it always did.
    engine_level = _require_engine_level(engine, source_path)
    if engine_level is not None:
        dbg.engine_level = engine_level.text
    # boxed:end
    manifests = _load_ffi(args, config)
    log.info(
        "compile.start",
        source=str(source_path),
        emit=args.emit,
        run=args.run,
        driver=args.driver,
        target=args.target,
        checker=None if args.skip_check else args.checker,
    )
    module: dict[str, Any] | None = None
    llvm_text: str | None = None
    outputs: dict[str, str] = {}
    status = "ok"
    bridge = None
    join_check: Callable[[], None] | None = None
    # `pyscriptc build` compiles one console script: the project, the script
    # name and the `module:attr` contract it points at (issue #1467).
    script_spec: dict[str, Any] | None = getattr(args, "project_script", None)

    def await_check() -> None:
        """Join the overlapped pyrefly preflight and re-raise its verdict.

        The join keeps the serial check's position in the diagnostic order: it
        runs before the fence report, the run note and the result print, and it
        is awaited again on the error path so a check failure outranks an
        emit/link error exactly as the serial order does.
        """
        nonlocal join_check
        join: Callable[[], None] | None = join_check
        join_check = None
        if join is None:
            return
        join()
        dbg.end("check", module)

    try:
        # Default inference (issue #1305): the pins run when the plain
        # compile asks for them. The compile lowers the tree once with no
        # bridge, reads the fences that pass produced, and runs the engine
        # only when a fence is one the engine's proofs could clear
        # (`pyscriptc.infergate`). A tree whose source already carries
        # every annotation, and a tree whose fences the engine cannot
        # touch, pay nothing for the engine: no checker server starts and
        # the pins stay empty. The `noinfer` debug topic
        # (`PYSC_DEBUG=noinfer`, issue #1305, developer bisect tool only)
        # takes the engine out without a CLI flag; the topic is never
        # silent (the stages row and the summary record it).
        infer_disabled = thas(dbg.topics, "noinfer")
        if infer_disabled:
            dbg.infer_info = {
                "skipped": "disabled",
                "pins": 0,
                "callSites": 0,
                "ms": 0,
            }
        dbg.begin("lower")
        # boxed:begin
        island_names = config.island_imports()
        # Issue #2231: the compile always compiles. A function pyscriptc
        # cannot lower natively routes to the embedded-CPython island with
        # a note in the audit stream; --strict restores the fence-hard
        # refusal, and an explicit --fallback/--island stays valid either
        # way.
        strict_mode: bool = bool(getattr(args, "strict", False))
        # A cross-compile cannot honor the always-compiles promise: the
        # island embeds a libpython, and only the host's exists. The honest
        # contract under --target is the strict one - the same programs
        # compile that always did - and an explicit --no-strict asks for
        # the island anyway (its content then answers with the explain-only
        # cross-built-libpython note). Native-target compiles keep the
        # tiered default (issue #2231, issue #2261).
        cross_target: bool = bool(getattr(args, "target", None))
        # The island runtime is unproven on windows-arm64: an islanded
        # binary crashes in the loader there (the threads parity sample,
        # empty stdout with a status-correctness exit), while the same
        # shape compiles native and runs clean. Until the platform lane
        # carries a proven libpython embed, the honest contract on that
        # host is the strict one - the same promise cross-compile makes -
        # and --no-strict re-asks for the island explicitly (issue #2231,
        # issue #2264).
        unproven_island_host: bool = sys.platform == "win32" and platform.machine().lower() in {"arm64", "aarch64"}
        fallback: bool = (
            (not strict_mode and not cross_target and not unproven_island_host)
            or getattr(args, "fallback", None) == "cpython"
            or bool(getattr(args, "island", False))
            or bool(getattr(args, "force_island", False))
            or config.fallback_definitions()
        )
        # N2 (issue #1308): the default island routing is on, so an import
        # outside the closed table routes to the island with no flag. A
        # named policy lane (`compile`, `replace`, `extern`) pins that
        # import off the island; there is no opt-out flag. The policy is
        # installed per lowering pass (`lower_once`): the gate may lower
        # the tree twice, and the context is a module-level switch.
        # boxed:end
        # One resolution feeds the module roots and the data staging.
        dep_report = deps.compile_report(source_path)
        dep_roots, checker_roots, dep_lanes = (
            _dependency_roots(source_path, config, report=dep_report) if dep_report is not None else ([], [], {})
        )
        binary: Path = Path(args.output) if args.output else _artifact_base(args, source_path)
        if ((args.target and thas(args.target, "windows")) or sys.platform == "win32") and not binary.suffix:
            binary = binary.with_suffix(".exe")
        data_root = (
            _stage_dependency_data(source_path, config, args, binary, report=dep_report)
            if dep_report is not None
            else None
        )
        # boxed:begin
        from pyscriptc import package as _package

        staged_data: list[tuple[Path, bytes]] = []
        staged_program_name = source_path.resolve().name
        if source_path.is_dir() and (fallback or args.program):
            # Issue #665: a program-island compile stages the program
            # directory's files beside the binary (under the same relative
            # paths), so a relocated run resolves sibling data files against
            # the copy instead of the compile-time tree.
            staged_data = _collect_program_data(source_path)
            # The selfpack (issue #678 follow-up): when the program IS the
            # pyscriptc package under the island tier, its data files ride the
            # embedded payload and the binary stays one file. Staging them a
            # second time beside the binary would leave a 6 MB tree the run
            # never reads (the extracted copy wins the rebase), so a
            # self-packaged compile stages nothing.
            if staged_data and fallback and source_path.resolve().name == "pyscriptc":
                from pyscriptc.selfpack import DATA_FILES as _sp_files

                staged_names = {rel.as_posix() for rel, _body in staged_data}
                if all(name in staged_names for name in _sp_files):
                    staged_data = []
        elif source_path.is_file() and fallback:
            # Issue #2510: a script compile's import surface is its sibling
            # directory, but only the import-artifact shape becomes payload.
            # Arbitrary sibling data keeps divergence 46 exactly as before.
            staged_data = _collect_script_payload_data(source_path)
            staged_program_name = source_path.resolve().parent.name
        _package._STAGED_DATA_TARGET = (
            binary.parent / "pyscriptc-data" / staged_program_name if staged_data and fallback else None
        )
        if source_path.is_file() and staged_data and fallback:
            _package.stage_program_data(source_path.parent, staged_data)

        # boxed:end
        def lower_once(with_bridge: Any) -> tuple[dict[str, Any] | None, str]:
            """Lower the tree once, with the given bridge (None for the plain pass).

            The island policy and the definitions tier are context managers
            over module-level state, so each pass installs its own.
            """

            with (
                island_policy(island_names, True, config.native_pinned_imports()),
                boxed_definitions(fallback),
                boxed_force_island(bool(getattr(args, "force_island", False))),
            ):
                if script_spec is not None:
                    # A console script lowers through the same pipeline as a
                    # program directory (issue #1467): project.py resolves
                    # the `module:attr` contract and retargets the entry;
                    # every other stage (deps roots, FFI, lanes, island
                    # routing, staged data) is this function's, shared with
                    # the direct compile.
                    from pyscriptc import project as _project

                    return _project.lower_script(
                        tacc(script_spec, "pyproject"),
                        tacc(script_spec, "name"),
                        bridge=with_bridge,
                        ffi=manifests,
                        target=args.target,
                        dep_roots=dep_roots,
                        dep_lane_report=dep_lanes,
                        resource_root=str(data_root) if data_root else "",
                        compile_config=config,
                        staged_data=staged_data,
                        bridged=with_bridge is not None,
                    )
                if source_path.is_dir():
                    lowered_dir: tuple[dict[str, Any], str] = lower_directory(
                        source_path,
                        program_mode=args.program,
                        bridge=with_bridge,
                        ffi=manifests,
                        target=args.target,
                        dep_roots=dep_roots,
                        dep_lane_report=dep_lanes,
                        resource_root=str(data_root) if data_root else "",
                        config=config,
                        staged_data=staged_data,
                        bridged=with_bridge is not None,
                    )
                    return lowered_dir[0], lowered_dir[1]
                if source_path.is_file():
                    lowered_file: tuple[dict[str, Any], str] = lower_file(
                        str(source_path),
                        bridge=with_bridge,
                        timings=dbg.timings_map,
                        ffi=manifests,
                        target=args.target,
                        dep_roots=dep_roots,
                        dep_lane_report=dep_lanes,
                        resource_root=str(data_root) if data_root else "",
                        config=config,
                        staged_data=staged_data,
                        bridged=with_bridge is not None,
                    )
                    return lowered_file[0], lowered_file[1]
                raise IRError(f"source not found: {source_path}")

        try:
            # The plain compile: no bridge, no engine. Its fences are what
            # the gate reads (the inference gate, `pyscriptc.infergate`).
            module, source = lower_once(None)
            if module is None:
                raise IRError("internal: lowering produced no module")
            if not infer_disabled:
                from pyscriptc.infergate import needs_inference

                if needs_inference(module) or getattr(args, "bridge", None):
                    dbg.begin("bridge")
                    # The pins are a package-wide fact (`pyscriptc infer`):
                    # the checker proves the type of every argument at
                    # every call site, and the sites that agree pin the
                    # parameter. The checker then re-checks a pinned copy
                    # of each module, so the return and local types it
                    # derives from a pinned parameter agree with what the
                    # lowerer will apply.
                    from pyscriptc.factsbridge import BridgeProvider, CheckerBridge
                    from pyscriptc.inferrunner import (
                        build_facts,
                        facts_as_pins,
                        has_unannotated_params,
                        pinned_facts,
                    )

                    dbg.begin("infer")
                    infer_started = time.perf_counter()
                    # The skip fast path (issue #1317): a tree with no
                    # unannotated parameter has nothing for the engine to
                    # prove, so no checker server starts and the pins stay
                    # empty. The mirror re-check would prove nothing, so it
                    # is skipped too.
                    infer_skipped = not has_unannotated_params(source_path)
                    facts = build_facts(source_path, skip=infer_skipped)
                    pins = facts_as_pins(facts)
                    pinned = pinned_facts(source_path, facts) if source_path.is_dir() and not infer_skipped else {}
                    dbg.infer_info = {
                        "skipped": 1 if infer_skipped else 0,
                        "pins": len(facts.pins),
                        "callSites": len(facts.calls),
                        "ms": int((time.perf_counter() - infer_started) * 1000.0),
                    }
                    dbg.end("infer")
                    # The bridge opens only when the engine had something
                    # to prove: a tree with no unannotated parameter keeps
                    # the lowering it had before the default flip (the
                    # bridge would answer expression facts the compiler
                    # already proves, and a compile that lowers the same
                    # program must read the same). `--bridge` still asks
                    # for the checker map explicitly.
                    provider_name: str = getattr(args, "bridge", None) or "pyrefly"
                    if source_path.is_dir():
                        # A directory compile lowers one unit at a time, so
                        # the bridge is a provider: one bridge per unit. The
                        # pins ride every bridge, the way `pyscriptc infer`
                        # wires them.
                        provider = BridgeProvider(provider_name, strict=False, pins=pins)
                        provider.pinned = pinned
                        provider.open()
                        bridge = provider
                    else:
                        bridge = CheckerBridge.for_path(source_path, provider_name, strict=False)
                        bridge.call_site_facts = pins
                    # The second pass: the same tree, with the engine's
                    # proofs wired. The bridged module is the answer: the
                    # bridge only supplies types the checker proved, so
                    # every fence that differs between the two passes is
                    # a consequence of a missing proof, and the bridged
                    # reading is the one the source supports.
                    bridged_module, bridged_source = lower_once(bridge)
                    if bridged_module is not None:
                        module = bridged_module
                        source = bridged_source
                    dbg.end("bridge")
                else:
                    # The gate closed: the plain compile's fences are not
                    # ones the engine could clear, so it never runs.
                    dbg.infer_info = {
                        "skipped": 1,
                        "reason": "no fence the engine could clear",
                        "pins": 0,
                        "callSites": 0,
                        "ms": 0,
                    }
            # The native-plane data rebase (issue #1635): the staged tree
            # must exist beside the binary whichever plane the program
            # takes. The island bootstrap staged it from inside the island
            # path, so a program that now compiles native (the point of the
            # rebase) would ship no tree at all. The write is idempotent
            # (same bytes), so a mixed-plane program that already staged
            # through the island pays a second copy of the same writes.
            if staged_data and _package.stage_program_data_target() is not None:
                _package.stage_program_data(source_path, staged_data)
        # boxed:begin
        finally:
            _package._STAGED_DATA_TARGET = None
        # boxed:end
        if module is None:
            raise IRError("internal: lowering produced no module")
        if bridge is not None and hasattr(bridge, "close"):
            bridge.close()
        dbg.end("lower", module)
        dbg.exclude("lower", "parse")
        if args.run:
            args.emit = "bin"
        no_notes: list[Any] = []
        for note in module.pop("_notes", no_notes):
            print(note, file=sys.stderr)
        if getattr(args, "specializations", False) and not tacc(module, "fences"):
            # Issue #1309: the specialization report is a report, not a
            # build: the lowering already ran (its rows ride the module
            # record), so the compile answers the question and exits before
            # the checker, the emit or the link. A fenced module takes the
            # normal fence path instead: the PS1207 refusal is the answer
            # the marker's assertion failed, and the report would hide it.
            from pyscriptc.lower._specialize import render_specializations

            print(render_specializations(tget(module, "specializations", [])))
            return 0
        # boxed:begin
        fallback_map = tget(module, "fallback")
        from pyscriptc import boxed as _boxed

        if fallback_map is None:
            all_names: list[str] = [tacc(record, "name") for record in tget(module, "functions", [])]
            fallback_map = _boxed.plane_map(
                [],
                [{"name": n} for n in dict.fromkeys(all_names)],
                tget(module, "entry"),
            )
        # boxed:end
        tset(state, "stage", "check")
        if not args.skip_check:
            dbg.begin("check")
            # The pyrefly preflight needs only the source and the search roots,
            # never the module, so on the plain `--emit bin` path it overlaps
            # validate/emit/link and is awaited before the first diagnostic the
            # serial order would print after it. The boxed island lane keeps
            # the serial call (its diagnostics filter through `plane_map`), and
            # `PYSC_NO_CHECK_OVERLAP=1` opts out entirely.
            overlap: bool = args.checker == "pyrefly" and args.emit == "bin" and not _check_overlap_disabled()
            # boxed:begin
            overlap = overlap and not fallback
            # boxed:end
            if overlap:
                from pyscriptc.check import start_pyrefly

                join_check = start_pyrefly(
                    source_path,
                    [*_manifest_stub_roots(manifests), *checker_roots],
                )
            else:
                run_checker(
                    source_path,
                    args.checker,
                    [*_manifest_stub_roots(manifests), *checker_roots],
                    # boxed:begin
                    plane_map=fallback_map,
                    fallback=fallback,
                    # boxed:end
                )
                dbg.end("check", module)
        tset(state, "stage", "validate")
        dbg.begin("validate")
        validate_module(module)
        dbg.end("validate", module)
        if dbg.wants("verify"):
            tset(state, "stage", "verify")
            dbg.begin("verify")
            _verify_ir(module, dbg)
            dbg.end("verify", module)
        ir_path = _output_path(args, source_path, ".ir.json")
        if args.emit == "ir" or tacc(module, "fences") or dbg.debug_dir is not None:
            ir_path.parent.mkdir(parents=True, exist_ok=True)
            _write_text(ir_path, json.dumps(node_to_dict(module), indent=2) + "\n")
            tset(outputs, "ir", str(ir_path))
            log.info("emit.ir", output=str(ir_path))
        if tacc(module, "fences"):
            await_check()
            module_fences: list[dict[str, str]] = tacc(module, "fences")
            tset(state, "fence_count", len(module_fences))
            tset(state, "fence_families", _fence_families(module_fences))
            tset(state, "fence_codes", _histogram(module_fences, "code"))
            log.info(
                "check.fences",
                count=len(module_fences),
                codes=[tacc(fence, "code") for fence in module_fences],
            )
            print(render_fences(module, source), file=sys.stderr)
            # Issue #2231: the audit stream rides the report even on the
            # fenced path, so an agent reads why the compile refused (and
            # what would island) without parsing the stderr rendering.
            report_path = _output_path(args, source_path, ".report.json")
            from pyscriptc.audit import compile_notes

            fence_report: dict[str, Any] = {
                "target": str(source_path),
                "outcome": "fences",
                "planeMap": fallback_map,
                "notes": compile_notes(module_fences, fallback_map),
            }
            try:
                _write_text(report_path, json.dumps(fence_report, indent=2) + "\n")
            except OSError:
                # The report is advisory: a fenced compile still exits 3
                # when the derived path is unwritable (`-o /dev/null`).
                pass
            status = "fences"
            tset(state, "outcome", "fences")
            return 3
        # Issue #2233's per-module strictness evaluates ahead of the emit
        # branches, so the promotion bites identically for ir/mir/bin
        # outputs. The report block below reuses these values.
        strict_modules: set[str] = {
            name.strip() for name in str(getattr(args, "strict_modules", "") or "").split(",") if name.strip()
        }
        offending: list[dict[str, Any]] = []
        if strict_modules:
            from pyscriptc.audit import compile_notes as _compile_notes

            pre_notes = _compile_notes(
                [*(tget(module, "islandFences") or []), *(tget(module, "fences") or [])], fallback_map
            )
            offending = [
                note
                for note in pre_notes
                if tget(note, "plane") == "island"
                and strict_modules & _note_module_names(tget(tget(note, "span") or {}, "file"), source_path)
            ]
        if offending:
            # The refusal report is the strict compile's shape (issue
            # #2233): outcome fences, the notes naming what islanded in the
            # strict modules, the strict module list itself. Emission never
            # happens, exactly as under --strict.
            report_path = _output_path(args, source_path, ".report.json")
            report_path.parent.mkdir(parents=True, exist_ok=True)
            refusal_report: dict[str, Any] = {
                "target": str(source_path),
                "outcome": "fences",
                "planeMap": fallback_map,
                "notes": pre_notes,
                "strictModules": sorted(strict_modules),
            }
            try:
                _write_text(report_path, json.dumps(refusal_report, indent=2) + "\n")
            except OSError:
                pass
            for note in offending:
                span = tget(note, "span") or {}
                location = f"{tget(span, 'file') or source_path}:{tget(span, 'line') or 1}"
                code = tget(note, "code") or str(tget(note, "kind") or "note")
                unit = tget(note, "unit")
                message = str(tget(note, "message") or "")
                if unit and str(unit) not in message:
                    message = f"{unit}: {message}" if message else str(unit)
                print(f"{location}: {code}: {message} (strict module, compile-audit/1)", file=sys.stderr)
            print(
                f"pyscriptc: {len(offending)} note(s) promote to errors under --strict-modules; "
                f"the rest of the audit is in {report_path.name}",
                file=sys.stderr,
            )
            tset(state, "outcome", "fences")
            return 3
        if args.emit == "ir":
            print(ir_path)
            return 0
        if args.emit == "mir":
            from pyscriptc.mirlower import lower_module
            from pyscriptc.mirprint import print_module

            mir_path = _output_path(args, source_path, ".mir")
            mir_path.parent.mkdir(parents=True, exist_ok=True)
            _write_text(mir_path, print_module(lower_module(module)))
            tset(outputs, "mir", str(mir_path))
            print(mir_path)
            return 0
        # boxed:begin
        requires_lp = bool(
            tget(module, "islandSource")
            or (fallback_map and any(p == _boxed.ISLAND for p in tget(fallback_map, "functions", {}).values()))
            or (fallback_map and any(p == _boxed.ISLAND for p in tget(fallback_map, "classes", {}).values()))
            or (fallback_map and tget(fallback_map, "moduleTopLevel") == _boxed.ISLAND)
            or config.island_imports()
        )
        report_data: dict[str, Any] = {
            "target": str(source_path),
            "planeMap": fallback_map,
            "fallback": fallback_map,
            "requiresLibpython": requires_lp,
            "islandImports": list(config.island_imports()),
            "backendBindings": backend_provenance(manifests),
        }
        if script_spec is not None:
            # A direct compile's report plus the console-script provenance
            # (issue #1467): which [project.scripts] entry this artifact is.
            tset(
                report_data,
                "script",
                {
                    "name": tacc(script_spec, "name"),
                    "entry": f"{tacc(script_spec, 'module')}:{tacc(script_spec, 'attr')}",
                    "project": str(tacc(script_spec, "pyproject")),
                },
            )
        from pyscriptc.audit import compile_notes

        audit_fences: list[dict[str, Any]] = [
            *(tget(module, "islandFences") or []),
            *(tget(module, "fences") or []),
        ]
        audit_note_list: list[dict[str, Any]] = compile_notes(audit_fences, fallback_map)
        tset(report_data, "notes", audit_note_list)
        # The strict-modules surface resolved ahead of the emit branches;
        # the report carries it so the audit records the promotion.
        if strict_modules:
            tset(report_data, "strictModules", sorted(strict_modules))
            if offending:
                tset(report_data, "outcome", "fences")
        report_path = _output_path(args, source_path, ".report.json")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        _write_text(report_path, json.dumps(report_data, indent=2) + "\n")
        # Issue #2231's stderr summary: the always-compiles posture is
        # warnings-not-fences, and a warning the user never sees is neither.
        # One line, only when something actually rode the island - a fully
        # native compile prints nothing, exactly as before the flip. The
        # machine-readable stream stays the report's; this line is the
        # human pointer to it.
        # Issue #2316: the human lines filter per diagnostic family. The
        # selection never touches the report stream above - machine data
        # stays complete - only which notes the summary line still speaks
        # for. A unit whose every note is filtered out drops from the count,
        # and a fully filtered selection prints nothing, which is what
        # --no-warn always meant.
        warn_selection = _warn_selection(getattr(args, "warn", None))
        island_units: list[str] = sorted(
            {
                str(tget(note, "unit"))
                for note in audit_note_list
                if tget(note, "plane") == "island"
                and tget(note, "unit")
                and _warn_note_enabled(warn_selection, str(tget(note, "code") or ""))
            }
        )
        if island_units and not strict_mode:
            shown = ", ".join(island_units[:3])
            more = f" and {len(island_units) - 3} more" if len(island_units) > 3 else ""
            print(
                f"note: {len(island_units)} unit{'s' if len(island_units) != 1 else ''} "
                f"compile{'s' if len(island_units) == 1 else ''} on the island plane: "
                f"{shown}{more} - correct either way, native is faster; "
                f"{report_path.name} names why (compile-audit/1)",
                file=sys.stderr,
            )
        # boxed:end
        if getattr(args, "check_only", False):
            # The check verdict (#2279): the pipeline ran through lowering,
            # validation and the audit stream; emission is what check exists
            # to skip. Exit 0 - compilability is a warning-axis since the
            # always-compiles flip, and the strictness flags are the funnel
            # control (`check --strict` refuses exactly as compile does).
            await_check()
            island_note_units: list[str] = sorted(
                {
                    str(tget(note, "unit"))
                    for note in audit_note_list
                    if tget(note, "plane") == "island" and tget(note, "unit")
                }
            )
            outcome = "native" if not island_note_units else "mixed"
            if (
                fallback_map
                and tget(fallback_map, "moduleTopLevel") == _boxed.ISLAND
                and not any(p == "native" for p in tget(fallback_map, "functions", {}).values())
            ):
                outcome = "island"
            tset(report_data, "outcome", outcome)
            tset(state, "outcome", outcome)
            if getattr(args, "json", False):
                print(json.dumps(report_data, indent=2))
            elif outcome == "native":
                print(f"ok: {source_path} compiles native")
            else:
                count = len(island_note_units)
                print(
                    f"ok: {source_path} compiles - {count} unit{'s' if count != 1 else ''} "
                    f"on the island plane (correct either way, native is faster)"
                )
            return 0
        call_args: list[Any] | None = _parse_args(args.args) if args.call else None
        # The nothing-to-run note prints after the checker's join so a pending
        # preflight failure still surfaces without it (the serial order prints
        # the diagnostics alone).
        nothing_to_run: bool = args.run and not args.call and standalone_entry(module) is None
        tset(state, "stage", "emit")
        dbg.begin("emit_llvm")
        emit_fn = emit_llvm
        extra: dict[str, Any] = {"binding": args.emit in ("binding", "ext")}
        mir_lane = False
        if args.emit not in ("binding", "ext"):
            # The R4 strangler lane: HIR lowers to MIR and the LLVM text is
            # emitted from the MIR leaf slice. Opt-in only (PYSC_MIR); the
            # direct path stays the default. Imported lazily so the default
            # compile never loads the lane.
            from pyscriptc.miremit import emit_llvm_mir, mir_opt_in

            if mir_opt_in():
                emit_fn, extra = emit_llvm_mir, {}
                mir_lane = True
        llvm_text = emit_fn(
            module,
            args.call,
            call_args,
            standalone=args.emit == "bin",
            debug_info=debug_info,
            library=args.emit == "lib",
            wasm=bool(args.target and args.target.startswith("wasm32")),
            **extra,
        )
        dbg.end("emit_llvm", module)
        if mir_lane:
            # The B11 adapter recorded the per-function MIR-or-direct
            # verdict during the emit; hand it to the debug surface. Only
            # the MIR lane produces a plan, so the direct compile prints
            # nothing new.
            from pyscriptc.emit._mir_in import last_plan

            plan = last_plan()
            if plan is not None:
                lowered: int = tacc(plan, "lowered")
                records: list[dict[str, Any]] = tacc(plan, "fallbacks")
                dbg.set_mir(lowered, records)
        # The wasm thread refusal fires before the link, so a program that
        # cannot run threads on the target never reaches the compiler.
        refuse_unsupported_target(llvm_text, args.target)
        if args.emit == "lib":
            # The library bundle carries its own .ll: the archive's module
            # member is <stem>.o, so the stem must not be the -o directory.
            ll_path: Path = _library_dir(args, source_path) / f"{source_path.stem}.ll"
        else:
            ll_path = _output_path(args, source_path, ".ll")
        ll_path.parent.mkdir(parents=True, exist_ok=True)
        if llvm_text is None:
            raise IRError("internal: emit produced no LLVM text")
        target = getattr(args, "target", None) or ""
        if args.emit == "llvm" and getattr(args, "emit_implicit", False) and target.startswith("wasm32"):
            print(
                f"note: `--target {target}` without `--emit bin` writes the default textual LLVM artifact, "
                "not a runnable wasm module; pass `--emit bin` to produce `.wasm`",
                file=sys.stderr,
            )
        _write_text(ll_path, llvm_text)
        tset(outputs, "ll", str(ll_path))
        log.info("emit.llvm", output=str(ll_path))
        if dbg.wants("verify"):
            tset(state, "stage", "llvmverify")
            dbg.begin("llvmverify")
            _verify_llvm(ll_path, dbg, driver=args.driver or "clang", target=args.target)
            dbg.end("llvmverify")
        if args.emit == "llvm":
            print(str(ll_path))
            return 0
        if args.emit == "lib":
            tset(state, "stage", "archive")
            dbg.begin("archive")
            mobile = mobile_target(args.target) if is_mobile_target(args.target) else None
            uses_island = thas(ll_path.read_text(encoding="utf-8"), "ps_island_")
            if uses_island and args.target is not None:
                raise IRError(
                    "island fallback embeds the host CPython; "
                    "cross-compiling it needs a cross-built libpython (explain-only)"
                )
            # The typed-export widening (#2368): the module's typed public
            # functions join the archive surface in the rung-B seam's own
            # shape - the same analysis, the same LLVM scalar-ABI wrappers,
            # the same exception-guard shim, the same ownership contract
            # (copy in, copy out, ps_bind_free). An island-routed function
            # cannot cross the boundary, so it drops out of the export list
            # with a note instead of refusing the archive: the library mode
            # is island-tolerant by design.
            from pyscriptc import binding as _libbind

            export_units: list[Path] = []
            export_block = ""
            emitted_lib, skipped_lib = _libbind.analyze_binding(module)
            emitted_lib, dropped_lib = _libbind.filter_island_exports(emitted_lib, fallback_map)
            for name, reason in sorted(dropped_lib):
                print(f"note: {name} is not exported: {reason} (island plane)", file=sys.stderr)
            if emitted_lib:
                llvm_text = ll_path.read_text(encoding="utf-8")
                _write_text(ll_path, llvm_text.rstrip() + "\n\n" + _libbind.render_binding_llvm_shim(emitted_lib))
                shim_c = _library_dir(args, source_path) / f"{source_path.stem}_export_shim.c"
                shim_c.parent.mkdir(parents=True, exist_ok=True)
                _write_text(shim_c, _libbind.render_binding_shim(source_path.stem, emitted_lib))
                export_units.append(shim_c)
                export_block = "\n".join(_libbind.render_export_prototypes(emitted_lib))
            from pyscriptc import _resolve_version

            artifacts: dict[str, Path] = build_library(
                ll_path,
                _library_dir(args, source_path),
                target=mobile,
                driver=args.driver or ("clang" if mobile is not None else "zig"),
                sanitize=sanitize,
                record=dbg.commands,
                timings=dbg.timings_map,
                debug_info=debug_info,
                extra_units=export_units,
                export_block=export_block,
                export_symbols=_libbind.export_symbols(emitted_lib),
                version=_resolve_version(),
                desktop=mobile is None,
                include_island=uses_island,
                desktop_target=args.target if mobile is None else None,
            )
            dbg.end("archive")
            if uses_island:
                print(
                    "note: the archive carries the island runtime; link the consumer "
                    "with the host libpython (the same line the binary link uses)"
                )
            tset(outputs, "lib", str(tacc(artifacts, "archive")))
            tset(outputs, "header", str(tacc(artifacts, "header")))
            tset(outputs, "modulemap", str(tacc(artifacts, "modulemap")))
            wasm_artifact = artifacts.get("wasm")
            if wasm_artifact is not None:
                tset(outputs, "wasm", str(wasm_artifact))
            log.info("archive.library", output=str(tacc(artifacts, "archive")), target=args.target)
            print(str(tacc(artifacts, "archive")))
            if mobile is not None and mobile.family == "android":
                # The archive has no program headers; the 16 KB alignment is
                # the consumer's link-time decision, so say it where the
                # build finishes.
                print(
                    "note: link the archive into a shared object with "
                    + " ".join(ANDROID_PAGE_FLAGS)
                    + " (Google Play 16 KB page rule)"
                )
            return 0
        if args.emit == "binding":
            from pyscriptc import binding

            tset(state, "stage", "binding")
            dbg.begin("binding")
            base: Path = Path(args.output) if args.output else _artifact_base(args, source_path)
            stem = base.stem.removesuffix("_binding")
            shlib_name: str = binding.shared_library_name(stem, target=args.target)
            shlib_path: Path = base.parent / shlib_name
            binding_path: Path = base.parent / f"{stem}_binding.py"

            # The exported calls need an exception guard at the C ABI edge: a
            # raise unwinds with longjmp, and a ctypes caller leaves no handler
            # on the far side, so an unguarded call would report and exit the
            # host process. The shim is a C unit of the same link, generated
            # from the same function list the loader module is built from.
            binding_parts: tuple[list[dict[str, Any]], list[tuple[str, str]]] = binding.analyze_binding(module)
            emitted: list[dict[str, Any]] = binding_parts[0]
            skipped: list[tuple[str, str]] = binding_parts[1]
            island_violations: list[tuple[str, str]] = binding.island_binding_violations(emitted, fallback_map)
            if island_violations:
                detail = "; ".join(f"{name}: {reason}" for name, reason in island_violations)
                raise ExportBoundaryError(
                    "foreign bindings are zero-island; every exported call and the module initialization "
                    f"must stay native ({detail})"
                )
            dbg.set_binding(emitted, skipped)
            shim_path: Path = base.parent / f"{stem}_binding_shim.c"
            shim_path.parent.mkdir(parents=True, exist_ok=True)
            _write_text(shim_path, binding.render_binding_shim(stem, emitted))
            binding_ll_path: Path = base.parent / f"{stem}_binding.ll"
            llvm_text = ll_path.read_text(encoding="utf-8")
            _write_text(binding_ll_path, llvm_text.rstrip() + "\n\n" + binding.render_binding_llvm_shim(emitted))

            link_binary(
                binding_ll_path,
                shlib_path,
                driver=args.driver or "clang",
                target=args.target,
                record=dbg.commands,
                link_driver=args.linker,
                sanitize=sanitize,
                timings=dbg.timings_map,
                debug_info=debug_info,
                compile_units=[
                    *(unit for manifest in manifests for unit in manifest.compile_units()),
                    shim_path,
                ],
                link_units=[unit for manifest in manifests for unit in manifest.link_units()],
                link_flags=[flag for manifest in manifests for flag in manifest.link_flags()],
                include_dirs=[
                    directory for manifest in manifests if manifest.sources for directory in manifest.include_dir_list()
                ],
                shared=True,
            )

            binding_code: str = binding.render_binding_module(stem, shlib_name, emitted, skipped)
            binding_path.parent.mkdir(parents=True, exist_ok=True)
            _write_text(binding_path, binding_code)
            header_path: Path = base.parent / f"{stem}_binding.h"
            modulemap_path: Path = base.parent / "module.modulemap"
            _write_text(header_path, binding.render_binding_header(stem, emitted))
            _write_text(modulemap_path, binding.render_binding_modulemap(stem))

            tset(outputs, "shared", str(shlib_path))
            tset(outputs, "binding", str(binding_path))
            tset(outputs, "header", str(header_path))
            tset(outputs, "modulemap", str(modulemap_path))
            log.info(
                "emit.binding",
                output=str(binding_path),
                shared=str(shlib_path),
                emitted=len(emitted),
                skipped=len(skipped),
            )
            dbg.end("binding")
            print(str(binding_path))
            return 0
        if args.emit == "ext":
            from pyscriptc import binding, extmod

            tset(state, "stage", "ext")
            dbg.begin("ext")
            base = Path(args.output) if args.output else _artifact_base(args, source_path)
            stem = base.stem.removesuffix("_ext")
            extmod.check_ext_module_name(stem)
            shlib_path = base.parent / extmod.ext_module_filename(stem)

            # The exported surface and the scalar-ABI LLVM shim are the
            # binding one's; what changes is the caller: a generated C
            # extension glue (real PyCFunctions over the limited C API)
            # instead of a ctypes loader. The same zero-island contract
            # holds: an extension is imported into a CPython process, and
            # embedding a second interpreter inside it is meaningless.
            ext_parts: tuple[list[dict[str, Any]], list[tuple[str, str]]] = binding.analyze_binding(module)
            ext_emitted: list[dict[str, Any]] = ext_parts[0]
            ext_skipped: list[tuple[str, str]] = ext_parts[1]
            ext_island: list[tuple[str, str]] = binding.island_binding_violations(ext_emitted, fallback_map)
            if ext_island:
                detail = "; ".join(f"{name}: {reason}" for name, reason in ext_island)
                raise ExportBoundaryError(
                    "extension modules are zero-island; every exported call and the module initialization "
                    f"must stay native ({detail})"
                )
            dbg.set_binding(ext_emitted, ext_skipped)
            glue_path = base.parent / f"{stem}_ext.c"
            glue_path.parent.mkdir(parents=True, exist_ok=True)
            _write_text(glue_path, extmod.render_ext_glue(stem, ext_emitted))
            ext_ll_path = base.parent / f"{stem}_extbinding.ll"
            llvm_text = ll_path.read_text(encoding="utf-8")
            _write_text(ext_ll_path, llvm_text.rstrip() + "\n\n" + binding.render_binding_llvm_shim(ext_emitted))

            ext_link_flags: list[str] = [flag for manifest in manifests for flag in manifest.link_flags()]
            if sys.platform == "darwin":
                # The Python symbols resolve from the host interpreter at
                # import time, like every extension module on macOS.
                ext_link_flags.append("-undefined")
                ext_link_flags.append("dynamic_lookup")

            link_binary(
                ext_ll_path,
                shlib_path,
                driver=args.driver or "clang",
                target=args.target,
                record=dbg.commands,
                link_driver=args.linker,
                sanitize=sanitize,
                timings=dbg.timings_map,
                debug_info=debug_info,
                compile_units=[
                    *(unit for manifest in manifests for unit in manifest.compile_units()),
                    glue_path,
                ],
                link_units=[unit for manifest in manifests for unit in manifest.link_units()],
                link_flags=ext_link_flags,
                include_dirs=[
                    *(
                        directory
                        for manifest in manifests
                        if manifest.sources
                        for directory in manifest.include_dir_list()
                    ),
                    extmod.python_include_dir(),
                ],
                shared=True,
            )

            tset(outputs, "ext", str(shlib_path))
            log.info(
                "emit.ext",
                output=str(shlib_path),
                emitted=len(ext_emitted),
                skipped=len(ext_skipped),
            )
            dbg.end("ext")
            print(str(shlib_path))
            return 0
        if args.emit in ("asm", "obj"):
            suffix: str = ".s" if args.emit == "asm" else ".o"
            unit_path = _output_path(args, source_path, suffix)
            tset(state, "stage", "link")
            compile_unit(
                ll_path,
                unit_path,
                args.emit,
                driver=args.driver,
                target=args.target,
                record=dbg.commands,
                timings=dbg.timings_map,
                debug_info=debug_info,
            )
            outputs[args.emit] = str(unit_path)
            print(unit_path)
            return 0
        tset(state, "stage", "link")
        dbg.begin("link")
        # The compile-time permission policy (issue #1686 layer 1): the flags
        # serialize one rule per line into the manifest blob the generated
        # link unit embeds. Newlines in a rule would smuggle extra lines, so
        # they refuse the compile here.
        perm_rules: list[str] = []
        for flag, key in (("allow_read", "read"), ("allow_write", "write"), ("allow_net", "net")):
            for value in getattr(args, flag, None) or []:
                if "\n" in value or "\r" in value or not value:
                    raise IRError(f"--{flag.replace('_', '-')} values must be non-empty single lines: {value!r}")
                perm_rules.append(f"{key}={value}")
        if getattr(args, "deny_exec", False):
            perm_rules.append("exec=deny")
        perm_manifest: str | None = "\n".join(perm_rules) + "\n" if perm_rules else None
        if perm_manifest is not None and thas(llvm_text, "ps_island_"):
            # The enforcement chokepoint covers the runtime intrinsics only:
            # island-routed units execute inside embedded CPython, whose IO
            # does not cross them. The flags still bake and still enforce
            # over the native plane, but the audit stream must say the
            # artifact is partially enforced - --strict closes the hole by
            # refusing the island content outright (issue #1686 layer 1).
            print(
                "note: permission flags enforce over the native plane only; this artifact carries "
                "island-plane units whose IO runs inside embedded CPython unmediated - compile with "
                "--strict for a fully enforced artifact (compile-audit/permissions)",
                file=sys.stderr,
            )
        if args.target and args.target.startswith("wasm32") and binary.suffix != ".wasm":
            # The wasm driver has always written this artifact under the
            # `.wasm` name; resolve that name before the link so the path the
            # CLI verifies, prints and runs is the artifact that exists.
            binary = binary.with_suffix(".wasm")
        link_binary(
            ll_path,
            binary,
            driver=args.driver or "clang",
            target=args.target,
            record=dbg.commands,
            link_driver=args.linker,
            sanitize=sanitize,
            timings=dbg.timings_map,
            debug_info=debug_info,
            compile_units=[unit for manifest in manifests for unit in manifest.compile_units()],
            link_units=[unit for manifest in manifests for unit in manifest.link_units()],
            link_flags=[flag for manifest in manifests for flag in manifest.link_flags()],
            include_dirs=[
                directory for manifest in manifests if manifest.sources for directory in manifest.include_dir_list()
            ],
            embed_mode=getattr(args, "embed_python", None),
            engine_defines=(
                island_engine.engine_defines(engine) if engine is not None and thas(llvm_text, "ps_island_") else None
            ),
            # boxed:begin
            engine_pack=(
                island_engine.engine_pack_name(engine) if engine is not None and thas(llvm_text, "ps_island_") else None
            ),
            # boxed:end
            perm_manifest=perm_manifest,
        )
        if not binary.is_file():
            # Emission must never report success without the artifact it
            # promised (issue #2513). A silent linker/backend hole is an
            # internal compile error, not a successful outcome with a missing
            # output.
            raise IRError(f"compile completed without producing the requested binary {binary}")
        # boxed:begin
        # Issue #1247: an island link whose embed mode resolves to `host`
        # links the build host's libpython by absolute path: the binary runs
        # on the build machine and breaks on a machine without that Python.
        # The `.report.json` sidecar already carries the verdict
        # (`requiresLibpython`); the audit reads the artifact itself so the
        # build output carries it too. Only an island link can embed
        # libpython at all, so a native-only compile never pays the otool/
        # readelf call and prints nothing. `--allow-host-libpython` keeps the
        # deliberate host link a way through: the same message, downgraded to
        # a warning. `pyscriptc run` builds into the cache for this machine
        # (its binary is the host's own and never ships), so the audit gates
        # the shipping path only: `compile --emit bin`.
        if thas(llvm_text, "ps_island_") and not getattr(args, "internal_build", False):
            try:
                host_refs = bindeps.audit_libpython(binary)
            except bindeps.AuditError as exc:
                print(f"warning: {exc}", file=sys.stderr)
                host_refs = []
            if host_refs:
                dylibs = ", ".join(host_refs)
                message = (
                    f"the linked binary {binary} dynamically links the build host's libpython "
                    f"({dylibs}), so it runs only where that exact interpreter library exists; "
                    "rebuild with `--embed-python=bundle` to ship the pinned runtime next to the "
                    "binary (relocatable), or build with `--embed-python host` to accept the host link"
                )
                if getattr(args, "allow_host_libpython", False):
                    print(f"warning: {message}.", file=sys.stderr)
                else:
                    tset(state, "stage", "audit")
                    raise AuditError(f"{message}.")
        # boxed:end
        dbg.end("link")
        await_check()
        if nothing_to_run:
            print(
                'note: nothing to run: the file has no module-level script and no `if __name__ == "__main__":` '
                "body, so the binary exits 0 without output. Use --call FUNC [--args '[...]'] to run a function.",
                file=sys.stderr,
            )
        tset(outputs, "bin", str(binary))
        # boxed:begin
        # A bundle link writes a relocatable directory: the binary under
        # `bin/`, the runtime under `lib/` (the relative rpath points there).
        # The stdlib travels as a safe-trimmed zip of .pyc bodies (issue #659),
        # and the compile first manifest-checks every stdlib import of the
        # program against the zip the trim would produce, so a trimmed module
        # fails the build (PS4301), never the run.
        requested_embed: str | None = getattr(args, "embed_python", None)
        resolved_embed: str | None = requested_embed
        if resolved_embed != "host" and embed.resolve_mode(resolved_embed) == "bundle":
            resolved_embed = "bundle"
        # link_binary embeds libpython only when the module references the
        # island runtime, so a bundle resolved for a program without those
        # references would only wrap a plain executable in a directory the
        # run cache cannot hold (issue #1145). An explicit
        # --embed-python=bundle still stages: the relocatable directory is
        # the requested artifact.
        if resolved_embed == "bundle" and requested_embed != "bundle" and not thas(llvm_text, "ps_island_"):
            resolved_embed = "host"
        # The direct third-party import roots of the program, for the bundle's
        # site-packages tree (issue #660). A native-backed distribution among
        # them refuses the compile (PS4302) before anything is staged.
        dep_roots: list[str] = (
            sitedeps.third_party_roots(source_path, getattr(args, "bundle_exclude", []) or [])
            if resolved_embed == "bundle"
            else []
        )
        # Issue #1462: declared dependencies stage their locked, verified
        # wheel blobs into the bundle, narrowed to the transitive closure the
        # program's import roots need. A root no locked wheel provides — and a
        # compile with no dependency source at all — keeps the host-scan
        # staging as a warned legacy fallback.
        artifact_manifest: Any | None = None
        host_roots: list[str] = []
        if resolved_embed == "bundle":
            if dep_report is not None:
                from pyscriptc import bundlestaging

                artifact_manifest = _bundle_artifact_manifest(
                    source_path, dep_roots, getattr(args, "bundle_exclude", []) or []
                )
                provided = bundlestaging.provided_names(artifact_manifest)
                host_roots = [root for root in dep_roots if root.lower() not in provided]
                if host_roots:
                    print(
                        "warning: "
                        + ", ".join(host_roots)
                        + " staged from the compiler host's site-packages (legacy path): no "
                        "locked wheel provides them (declare the dependency, or "
                        "--bundle-exclude the root if the host supplies it or the import is dead)",
                        file=sys.stderr,
                    )
            elif dep_roots:
                host_roots = dep_roots
                print(
                    "warning: staging dependencies from the compiler host's site-packages "
                    "(legacy path); declare them (pyproject, PEP 723 or a lock) so the "
                    "locked wheels stage instead",
                    file=sys.stderr,
                )
        if resolved_embed == "bundle":
            # Absence-tolerated imports (try/except ImportError guards,
            # TYPE_CHECKING, the availability-check idiom) cannot hard-refuse:
            # their guard encodes exactly the semantics of a missing module.
            # Required roots keep the PS4302 refusal - a bundle that cannot
            # start is never a favor. Optional roots split instead: the pure
            # ones stage, the native-backed or absent ones drop with a note
            # and the program treats them as missing, as the guard expects.
            optional_dep_roots = sitedeps.optional_third_party_roots(
                source_path, getattr(args, "bundle_exclude", []) or []
            )
            required_hosts = [root for root in host_roots if root not in optional_dep_roots]
            optional_hosts = [root for root in host_roots if root in optional_dep_roots]
            sitedeps.check_pure(required_hosts, getattr(args, "bundle_exclude", []) or [])
            if optional_hosts:
                keep, dropped = sitedeps.split_pure_optional(optional_hosts)
                for root, reason in sorted(dropped.items()):
                    print(
                        f"note: optional import {root} is not carried in the bundle "
                        f"({reason}); its import guard treats it as absent, exactly as "
                        "the guard expects",
                        file=sys.stderr,
                    )
                host_roots = required_hosts + keep
            pack = embed.lock_pack()
            pack_directory = embed.ensure_pack(pack)
            embed_version = embed.python_version()
            trim: str = getattr(args, "embed_stdlib", None) or stdlibzip.DEFAULT_MODE
            carried = stdlibzip.carried_modules(pack_directory, embed_version, trim)
            stdlibzip.manifest_check(
                carried,
                _stdlib_imports(source_path),
                trim,
                interpreter=stdlibzip.interpreter_modules(pack_directory, embed_version),
            )
        if resolved_embed == "bundle":
            pack = embed.lock_pack()
            staged: Path = embed.stage_bundle(
                binary,
                embed.pack_dir(pack),
                embed.python_version(),
                binary,
                stdlib_mode=getattr(args, "embed_stdlib", None) or stdlibzip.DEFAULT_MODE,
                dependency_roots=host_roots,
                dependency_excludes=getattr(args, "bundle_exclude", []) or [],
                with_headers=bool(getattr(args, "embed_headers", False)),
                strip_runtime=bool(getattr(args, "strip_runtime", False)),
                artifact_manifest=artifact_manifest,
                dep_cache=deps.cache_root(),
            )
            tset(outputs, "bin", str(staged))
            binary = staged
        # The onefile output: the staged bundle travels appended to a small
        # stub, which extracts it into the cache on the first run and execs
        # it on every run. The unpacked bundle stays on disk (it is the
        # payload's source), but the shipped artifact is the single file.
        if getattr(args, "onefile", False):
            if resolved_embed != "bundle":
                raise IRError("--onefile needs --embed-python=bundle")
            bundle_dir = binary.parent.parent
            onefile_path = bundle_dir.parent / f"{bundle_dir.name}.onefile"
            built = onefile.build(bundle_dir, binary.name, onefile_path)
            tset(outputs, "bin", str(built))
            tset(outputs, "onefile", str(built))
            binary = built
        # Issue #668: an engine runtime pack stages its own relocatable
        # directory: the binary under `bin/`, the engine runtime under
        # `lib/` (the shared library, the portable libraries it needs and
        # the engine's stdlib tree), with the relative rpath pointing
        # there. The stage is the engine's own (the CPython bundle's
        # stdlib trim and site-packages staging do not apply to it).
        if engine is not None and island_engine.uses_pack(engine) and thas(llvm_text, "ps_island_"):
            pypy_pack = embed.lock_pypy_pack()
            pypy_directory = embed.ensure_pypy_pack(pypy_pack)
            staged = embed.stage_pypy_bundle(binary, pypy_directory, pypy_pack.python, binary)
            tset(outputs, "bin", str(staged))
            binary = staged
        # boxed:end
        if not binary.is_file():
            # Bundle staging and onefile packing rewrite the binary path; the
            # success contract is still that the final artifact exists.
            raise IRError(f"compile completed without producing the requested binary {binary}")
        tset(state, "binary_bytes", binary.stat().st_size)
        log.info("link.binary", output=str(binary), driver=args.driver, target=args.target)
        if not args.run:
            print(str(binary))
            return 0
        tset(state, "stage", "run")
        log.info("run.start", binary=str(binary))
        dbg.begin("run")
        run_env = _run_environment(source_path)
        completed: subprocess.CompletedProcess = subprocess.run([str(binary.absolute()), *args.run_argv], env=run_env)
        dbg.end("run")
        code: int = 128 + (-completed.returncode) if completed.returncode < 0 else completed.returncode
        log.info("run.exit", binary=str(binary), code=code)
        return code
    except Exception as exc:
        status = "error"
        # A pending preflight verdict keeps its serial-order priority: it ran
        # before validate/emit/link, so its failure masks a later error.
        await_check()
        tset(state, "outcome", _compile_outcome(exc, tacc(state, "stage")))
        raise
    finally:
        report = dbg.render(module, outputs)
        if report:
            print(report, file=sys.stderr)
        dbg.write_dir(module, llvm_text, outputs, status)


def _stdlib_imports(source_path: Path) -> list[str]:
    """The absolute stdlib import names of the program, for the bundle manifest check.

    Relative imports stay inside the program tree and third-party imports go
    through the site-packages bundle (issue #660), so only stdlib roots reach
    the check. `sys.stdlib_module_names` of the running interpreter answers
    it: the compiler and the pack share the 3.14 stdlib.
    """

    from pyscriptc.imports import collect_imports

    names: set[str] = set()
    for site in collect_imports(source_path):
        if tacc(site, "level") > 0 or not tacc(site, "name") or tacc(site, "optional"):
            # A guarded optional import already encodes absence as a valid
            # answer: its `except ImportError` path is the program semantics,
            # so the trim does not have to carry the probed module (issue
            # #2528). An unguarded site of the same name still reaches the
            # manifest check through its own row.
            continue
        root: str = tacc(site, "name").split(".")[0]
        if root not in sys.stdlib_module_names:
            continue
        # A stdlib name the running platform cannot import (msvcrt on POSIX,
        # winreg on Linux) is unreachable on this host, so a bundle for this
        # platform never carries it and the manifest check must not either.
        if root not in sys.modules and importlib.util.find_spec(root) is None:
            continue
        names.add(tacc(site, "name"))
    return [name for name in sorted(names)]


def _dependency_roots(
    source_path: Path, config: Config, report: dict[str, Any] | None = None
) -> tuple[list[Path], list[Path], dict[str, dict[str, str]]]:
    """The dependency source roots the compile may import (issue #398).

    The deps report's `sourceRoots`, one directory per pure-Python
    dependency, become extra module roots of the compile. The `[imports]`
    lane table decides per import name: `compile` takes the dependency from
    the deps cache, and `replace`, `extern`, `island` and `refuse` behave
    exactly as they do today (the dependency contributes no root, so the
    import fences or binds on its own lane).

    The second value is `checker_roots`: all unpacked source roots from the
    deps cache (including island packages), so the preflight checker can
    resolve their modules without requiring host environment installation.

    The third value is the lane report the compiler fences against: every
    locked dependency keyed by its recorded import names (issue #408; the
    distribution-shaped module name when the wheel records none), with its
    lane and the lane hint, so a refused import names the distribution and
    what would unblock it.

    A source with no declared dependencies, or a project source that imports
    nothing external, has no roots and no resolver call, so such a compile
    never touches the network (`depsource.activation`). `report` is the
    compile's one deps report when the caller already holds it.
    """

    _load_compiler()
    if report is None:
        report = deps.compile_report(source_path)
    if report is None:
        no_roots: list[Path] = []
        no_checker_roots: list[Path] = []
        no_lanes: dict[str, dict[str, str]] = {}
        return no_roots, no_checker_roots, no_lanes
    roots: list[Path] = []
    checker_roots: list[Path] = []
    lanes: dict[str, dict[str, str]] = {}
    for package in tacc(report, "packages"):
        distribution = tacc(package, "name")
        module = distribution.lower().replace("-", "_").replace(".", "_")
        # The lane is the deps report's (pure, native, sdist from the lock
        # and the wheel tags); the `[imports]` table can only *keep* a
        # dependency off the compile lane, not put a native one on it.
        lane = tacc(package, "lane")
        hint = tget(package, "hint", "")
        policy = _dependency_lane(distribution, config)
        if policy != "compile":
            lane = policy
            hint = deps.POLICY_HINTS.get(policy, hint)
        entry = {
            "distribution": distribution,
            "lane": lane,
            "hint": hint,
        }
        root = tget(package, "source_root")
        if root:
            checker_roots.append(Path(root))
        names = tuple(tget(package, "import_names") or ())
        if not names:
            tset(entry, "importNames", deps.UNKNOWN_IMPORT_NAMES)
            lanes.setdefault(module, entry)
            if root and lane == "pure":
                roots.append(Path(root))
            continue
        if len(names) > 1:
            tset(entry, "provides", ", ".join(sorted(names)))
        for import_name in names:
            lanes.setdefault(import_name.lower(), entry)
        if root and lane == "pure":
            roots.append(Path(root))
    return roots, checker_roots, lanes


# boxed:begin
def _collect_program_data(source_path: Path) -> list[tuple[Path, bytes]]:
    """The program directory's files, program-relative (issue #665, widened #2530).

    A program-island compile carries the code in the binary, so a relocated
    run has no source tree: the sibling files the program opens
    (`Path(__file__).parent / "data.json"` and friends) need a home beside
    the binary. Everything is read at compile time, so the staged copy is
    the exact bytes the compile saw. `__pycache__` and dot directories are
    skipped, as the module discovery skips them.

    Python sources stage too (issue #2530): the meta_path finder serves the
    embedded text first, so the copies never execute as modules - but three
    program behaviors read them as files. `pkgutil.iter_modules` and the
    plugin-discovery shapes built on it (django management commands, flask
    and pytest plugin scanning) walk the package directories with the
    standard FileFinder; programs like virtualenv copy their own `.py`
    templates as data (activation scripts, ansiballz wrappers); and
    `inspect.getsource` opens the module file directly. Without the copies
    all three degrade silently in the island lane.
    """

    root = source_path.resolve()
    files: list[tuple[Path, bytes]] = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if path.is_dir():
            continue
        try:
            files.append((relative, path.read_bytes()))
        except OSError:
            continue
    return files


def _collect_script_payload_data(source_path: Path) -> list[tuple[Path, bytes]]:
    """The vendored payload beside one script, relative to the script directory.

    Single-file compiles close over importable sibling modules, but an
    island-routed extension module is not a `.py` unit: it executes through
    the embedded interpreter's ordinary file importer, so the binary has to
    carry the bytes. A wholesale copy of the script directory would turn
    every unrelated generated artifact into payload, so the staging rule is
    the import-closure shape instead: sibling Python sources, regular and
    namespace packages, importable extension modules, wheel metadata
    (`*.dist-info`) and their private-library directories (`*.libs`).
    """

    from pyscriptc.deps import EXTENSION_SUFFIXES

    root = source_path.resolve().parent
    files: list[tuple[Path, bytes]] = []
    seen: set[Path] = set()

    def add_file(path: Path) -> None:
        try:
            relative = path.relative_to(root)
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                return
            if relative in seen or not path.is_file():
                return
            files.append((relative, path.read_bytes()))
            seen.add(relative)
        except OSError:
            return

    def scan_tree(directory: Path) -> tuple[list[Path], bool]:
        tree_files: list[Path] = []
        import_tree = False
        for path in sorted(directory.rglob("*")):
            try:
                relative = path.relative_to(root)
            except ValueError:
                continue
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            if not path.is_file():
                continue
            tree_files.append(path)
            if path.suffix == ".py" or any(path.name.endswith(suffix) for suffix in EXTENSION_SUFFIXES):
                import_tree = True
        return tree_files, import_tree

    try:
        entries = sorted(root.iterdir())
    except OSError:
        return files
    for path in entries:
        if path.name.startswith(".") or path.name == "__pycache__":
            continue
        if path.is_file() and (
            path.suffix == ".py" or any(path.name.endswith(suffix) for suffix in EXTENSION_SUFFIXES)
        ):
            add_file(path)
        elif path.is_dir():
            tree_files, import_tree = scan_tree(path)
            if (
                (path / "__init__.py").is_file()
                or path.name.endswith(".dist-info")
                or path.name.endswith(".libs")
                or import_tree
            ):
                for tree_file in tree_files:
                    add_file(tree_file)
    return files


# boxed:end


def _stage_dependency_data(
    source_path: Path,
    config: Config,
    args: argparse.Namespace,
    binary: Path,
    report: dict[str, Any] | None = None,
) -> Path | None:
    """Stage the pure wheels' data files beside the emitted binary (issue #410).

    Only the compile lanes (`bin` and the `--run` that implies it) need the
    staged tree: the binary's `importlib.resources` searches the compile-time
    path, and the staged root sits next to the binary under the package's
    dotted path. Every other emit (`ir`, `llvm`, `asm`, `obj`, `lib`) lowers
    nothing that reads files beside the artifact, so staging would only
    leave an unused directory; the search-path constant is empty there and
    the behavior stays exactly as before.
    """
    _load_compiler()

    from pyscriptc.deps import data_files, stage_data_files

    if getattr(args, "emit", "") not in ("bin", "llvm") and not getattr(args, "run", False):
        return None
    if report is None:
        report = deps.compile_report(source_path)
    if report is None:
        return None
    collected: list[tuple[str, list[tuple[str, bytes]]]] = []
    for package in tacc(report, "packages"):
        policy = _dependency_lane(tacc(package, "name"), config)
        if policy != "compile" or tacc(package, "lane") != "pure":
            continue
        root = tget(package, "source_root")
        wheel = tget(package, "wheel")
        sha = tget(package, "sha256")
        if not root or not wheel or not sha:
            continue
        blob = deps.cache_root() / "blobs" / "sha256" / sha[:2] / f"{sha}.whl"
        if not blob.is_file():
            continue
        files = data_files(blob.read_bytes())
        if files:
            collected.append((tacc(package, "name"), files))
    return stage_data_files(collected, binary)


def _dependency_lane(distribution: str, config: Config) -> str:
    """The `[imports]` policy lane of one distribution, `compile` by default."""
    from pyscriptc.config import requirement_name

    name = requirement_name(distribution)
    module = name.lower().replace("-", "_").replace(".", "_")
    for key in (name, name.lower(), module, distribution):
        if key in config.imports:
            policy = config.imports[key]
            return policy
    star = tget(config.imports, "*")
    if star is not None and star != "compile":
        return star
    return "compile"


def _compile_outcome(error: BaseException, stage: str) -> str:
    """Map a compile failure onto the telemetry outcome vocabulary."""
    if isinstance(error, CheckFailed):
        return "check-failed"
    if stage == "link":
        return "build-error"
    if isinstance(error, SpikeError) or stage in ("lower", "validate", "emit"):
        return "lower-error"
    return "build-error"


def _verify_ir(module: dict[str, Any], dbg: Debug) -> None:
    """Run the structural IR verifier and record (or raise) its verdict.

    Debug only: a violation means lowering produced an IR the emitter would
    misread, so fail the compile with the verifier's own diagnostic instead
    of letting the drift surface as a wrong binary or a cc error.
    """

    errors = verify_module(module)
    dbg.ir_verifications.extend([{"code": error.code, "message": error.message} for error in errors])
    if errors:
        raise errors[0]


def _verify_llvm(ll_path: Path, dbg: Debug, driver: str, target: str | None) -> None:
    """Verify the emitted LLVM module and record (or raise) its verdict."""

    result = verify_module_text(ll_path, driver=driver, target=target)
    info: dict[str, Any] = result.as_dict()
    dbg.llvm_verification = info
    ok: bool = tacc(info, "ok")
    skipped: bool = tacc(info, "skipped")
    if not ok and not skipped:
        message: str = tacc(info, "message")
        raise LLVMVerifyError(f"the emitted LLVM module did not verify: {message}")


def _histogram(fences: list[dict[str, str]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for fence in fences:
        name = fence.get(key, "")
        tset(counts, name, counts.get(name, 0) + 1)
    result: dict[str, int] = {}
    for name in sorted([item for item in counts], key=lambda item: (-counts[item], item)):
        tset(result, name, counts[name])
    return result


def _fence_families(fences: list[dict[str, str]]) -> dict[str, int]:
    """Count fences per diagnostic family; `stdlib:<module>` collapses to `stdlib`."""
    counts: dict[str, int] = {}
    for fence in fences:
        family = family_of(tget(fence, "code", ""), tget(fence, "message", ""))
        if family.startswith("stdlib:"):
            family = "stdlib"
        tset(counts, family, counts.get(family, 0) + 1)
    result: dict[str, int] = {}
    for family in sorted([item for item in counts], key=lambda item: (-counts[item], item)):
        tset(result, family, counts[family])
    return result


def _parse_args(text: str) -> list[Any]:
    try:
        value = ast.literal_eval(text)
    except (SyntaxError, ValueError) as exc:
        raise IRError(f"--args is not a Python literal: {exc}") from exc
    if not isinstance(value, list):
        raise IRError("--args must be a list literal")
    return list(value)


def _artifact_base(args: argparse.Namespace, source: Path) -> Path:
    """Extensionless artifact path: beside the source, or under --out-dir."""
    if args.out_dir:
        return Path(args.out_dir) / source.stem
    return source.with_suffix("")


def _warn_selection(warn_tokens: list[str] | None) -> tuple[bool, dict[str, bool]]:
    """Resolve the --warn token list into (base, per-code overrides) - issue #2316.

    Tokens apply in order: `all`/`none` reset the base and clear overrides,
    a bare PS-code enables that family, `-PSxxxx` disables it. A selection
    carrying only bare positive codes implies a none base, so `--warn=PS2002`
    prints just that family while `--warn=-PS2007` keeps everything but one.
    """
    tokens = [item.strip() for token in (warn_tokens or []) for item in str(token).split(",") if item.strip()]
    positive_only = bool(tokens) and all(not item.startswith("-") and item not in ("all", "none") for item in tokens)
    base = not positive_only
    overrides: dict[str, bool] = {}
    for item in tokens:
        if item == "all":
            base = True
            overrides.clear()
        elif item == "none":
            base = False
            overrides.clear()
        elif item.startswith("-"):
            overrides[item[1:].upper()] = False
        else:
            overrides[item.upper()] = True
    return base, overrides


def _warn_note_enabled(selection: tuple[bool, dict[str, bool]], code: str) -> bool:
    base, overrides = selection
    return overrides.get(code.upper(), base) if code else base


def _output_path(args: argparse.Namespace, source: Path, suffix: str) -> Path:
    if args.output and args.emit == "ir" and suffix == ".ir.json":
        return Path(args.output)
    if args.output and args.emit == "mir" and suffix == ".mir":
        return Path(args.output)
    if args.output and args.emit == "llvm" and suffix == ".ll":
        return Path(args.output)
    if args.output and args.emit == "asm" and suffix == ".s":
        return Path(args.output)
    if args.output and args.emit == "obj" and suffix == ".o":
        return Path(args.output)
    if args.output and args.emit == "binding":
        base: Path = Path(args.output)
        stem = base.stem.removesuffix("_binding")
        return base.parent / f"{stem}{suffix}"
    if args.output:
        return Path(str(args.output) + suffix)
    if args.out_dir:
        return Path(args.out_dir) / f"{source.stem}{suffix}"
    return source.with_suffix(suffix)


def _write_text(path: Path, text: str) -> None:
    """`path.write_text(text, encoding="utf-8")`.

    The lowered `Path.write_text` takes no keywords, and the lowered
    `open` writes bytes as they come, so the utf-8 encoding is the
    `open(..., encoding="utf-8")` the host `write_text` performs.
    """

    with open(str(path), "w", encoding="utf-8") as handle:
        handle.write(text)
