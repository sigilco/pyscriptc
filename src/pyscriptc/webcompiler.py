# SPDX-License-Identifier: Apache-2.0
"""In-memory browser-profile compile API.

The browser compiler reuses the ordinary lowering and LLVM emission pipeline.
It deliberately stops at standalone wasm LLVM: process execution and linking
belong to the browser toolchain worker, not this Python API.
"""

from __future__ import annotations

import tempfile
import traceback
from pathlib import Path
from typing import Any

from pyscriptc.emit.llvm import emit_llvm
from pyscriptc.errors import SpikeError
from pyscriptc.ir import validate_module
from pyscriptc.lower import lower_file, render_fences

BROWSER_TARGET = "wasm32-wasi-musl"


def _result(**kwargs: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "success": False,
        "llvm": None,
        "fences": [],
        "diagnostics": "",
        "error": None,
        "target": BROWSER_TARGET,
    }
    out.update(kwargs)
    return out


def compile_source(source: str, filename: str = "main.py", target: str = BROWSER_TARGET) -> dict[str, Any]:
    """Compile one typed Python module to standalone wasm LLVM.

    This is the browser profile: no host checker, FFI, delegates, fallback,
    project discovery, package installation, or subprocess use. Unsupported
    code returns the same fences the CLI reports.
    """

    if target != BROWSER_TARGET:
        return _result(
            error={"code": "PSW001", "message": f"browser compile target must be {BROWSER_TARGET}"}, target=target
        )
    if not filename.endswith(".py"):
        return _result(error={"code": "PSW002", "message": "browser compile input must be a Python module"})
    try:
        with tempfile.TemporaryDirectory(prefix="pyscriptc-web-") as tmp:
            path = Path(tmp) / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
            module, original = lower_file(
                str(path), bridge=None, ffi=[], target=target, dep_roots=[], dep_lane_report={}
            )
            if module is None:
                return _result(error={"code": "PSW003", "message": "lowering produced no module"})
            if module.get("islandSource"):
                return _result(
                    error={
                        "code": "PSW004",
                        "message": "the browser compiler does not support CPython island fallback",
                    }
                )
            validate_module(module)
            fences = list(module.get("fences", []))
            if fences:
                return _result(
                    fences=fences,
                    diagnostics=render_fences(module, original),
                    error={"code": "PSW005", "message": "compilation stopped at lowering fences"},
                )
            llvm = emit_llvm(module, standalone=True, wasm=True)
            # The host driver applies these target-surface gates at link time;
            # the browser stops at LLVM, so they are applied before returning it.
            refused = [
                symbol
                for symbol in (
                    "ps_sub_",
                    "ps_mix_",
                    "ps_island_",
                    "ps_aproc_",
                    "ps_popen_",
                    "ps_pipe_",
                    "ps_sock_new",
                    "ps_sock_bind",
                    "ps_sock_connect",
                    "ps_stream_open",
                    "ps_os_symlink",
                    "ps_os_readlink",
                    "ps_os_pipe",
                    "ps_os_dup",
                    "ps_os_dup2",
                    "ps_os_kill",
                    "ps_os_killpg",
                    "ps_os_system",
                    "ps_thread_start2",
                    "ps_thread_new",
                    "ps_queue_new",
                    "ps_cond_init",
                    "ps_sem_new",
                    "ps_event_new",
                )
                if f"@{symbol}(" in llvm or (symbol.endswith("_") and symbol in llvm)
            ]
            if refused:
                return _result(
                    llvm=llvm,
                    error={
                        "code": "PSW006",
                        "message": "the browser WASI subset does not support " + ", ".join(sorted(set(refused))),
                    },
                )
            return _result(success=True, llvm=llvm, fences=[], diagnostics="")
    except SpikeError as exc:
        code = getattr(exc, "code", "PSW900")
        message = getattr(exc, "message", str(exc))
        return _result(error={"code": str(code), "message": str(message)})
    except Exception as exc:
        return _result(
            error={"code": "PSW999", "message": f"internal browser compiler error: {type(exc).__name__}: {exc}"},
            diagnostics=traceback.format_exc(limit=8),
        )
