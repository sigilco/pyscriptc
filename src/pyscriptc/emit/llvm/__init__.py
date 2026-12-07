"""The LLVM emitter, split by concern.

`_emitter` composes the areas into `Emitter` and emits textual LLVM without a
host process port. `_driver` owns the toolchain calls that turn emitted text
into a binary; those symbols load lazily so browser compilation does not import
the host subprocess/sysroot plane.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.emit._ir import standalone_entry
from pyscriptc.emit.llvm._emitter import Emitter, emit_llvm

_HOST_SYMBOLS = {
    "compile_unit",
    "link_binary",
    "refuse_unsupported_target",
    "runtime_dir",
    "sanitize_flags",
}


def __getattr__(name: str) -> Any:
    if name in _HOST_SYMBOLS:
        from pyscriptc.emit.llvm import _driver

        return getattr(_driver, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "Emitter",
    "compile_unit",
    "emit_llvm",
    "link_binary",
    "refuse_unsupported_target",
    "runtime_dir",
    "sanitize_flags",
    "standalone_entry",
]
