# SPDX-License-Identifier: Apache-2.0
"""Textual LLVM emission for one typed module, without host toolchain ports."""

from __future__ import annotations

from typing import Any

from pyscriptc.emit._ir import _items, _name_list, _opt_module_fallback, _opt_str, _opt_str_or_none
from pyscriptc.emit.llvm._abi import AbiMixin
from pyscriptc.emit.llvm._calls import CallsMixin
from pyscriptc.emit.llvm._core import CoreMixin
from pyscriptc.emit.llvm._exprs import ExprsMixin
from pyscriptc.emit.llvm._funcs import FuncsMixin
from pyscriptc.emit.llvm._ndarray import NdArrayMixin
from pyscriptc.emit.llvm._print import PrintMixin
from pyscriptc.emit.llvm._stdlib import StdlibMixin
from pyscriptc.emit.llvm._stmts import StmtsMixin
from pyscriptc.emit.llvm._tupkey import TupleKeyMixin
from pyscriptc.errors import IRError
from pyscriptc.ir import assert_same_cpython


class Emitter(
    AbiMixin,
    CallsMixin,
    CoreMixin,
    ExprsMixin,
    FuncsMixin,
    NdArrayMixin,
    PrintMixin,
    StdlibMixin,
    StmtsMixin,
    TupleKeyMixin,
):
    """Emits the textual LLVM IR of one module.

    The areas are mixins, one per concern, so the file that owns a piece of
    emission is the file that owns it. The composition order does not matter:
    no area calls `super()`, they all go through `self`.
    """


def _dwarf_emitter(module: dict[str, Any], debug_info: bool) -> Any:
    """The debug-metadata emitter, loaded only for debug-info emission."""
    if not debug_info:
        return None
    from pyscriptc.dwarf import DwarfEmitter

    return DwarfEmitter(_opt_str(module, "sourceFile"))


def emit_llvm(
    module: dict[str, Any],
    call: str | None = None,
    args: list[Any] | None = None,
    standalone: bool = False,
    debug_info: bool = False,
    library: bool = False,
    binding: bool = False,
    wasm: bool = False,
) -> str:
    """With `standalone` and no `call`, main does nothing: module level code is not lowered.

    `library` is the `--emit lib` shape: no `main`, an exported
    `pyscriptc_main` that initializes the runtime and runs the module entry,
    and default visibility on the exported symbols while everything else
    stays hidden.

    `binding` is the `--emit binding` shape: no `main`, an exported
    `pyscriptc_main` that initializes runtime state, with default visibility
    on function definitions so the shared library exports them.

    `wasm` targets the WASI command ABI: the entry becomes `@__main_argc_argv`
    and `%.*s` printf lengths truncate to i32 (wasm32 varargs are 32-bit).
    """
    assert_same_cpython(module)
    if _name_list(module, "fences"):
        raise IRError("refusing to emit LLVM while fences are present")
    # boxed:begin
    # The island top level (issue #613): the module body runs island-side,
    # so there is nothing native to run. The program is the island seed
    # alone, emitted as the no-op main with the island prologue. Native
    # functions that lowered clean may stay in the IR (the emitter skips
    # them); the seed's namespace holds the real definitions.
    fallback = _opt_module_fallback(module)
    if (
        fallback is not None
        and _opt_str_or_none(fallback, "moduleTopLevel") == "island"
        and call is None
        and not (library or binding)
    ):
        dwarf = _dwarf_emitter(module, debug_info)
        emitter = Emitter(module, dwarf, wasm=wasm)
        emitter.library = library
        emitter.binding = binding
        return emitter.emit_top_island()
    # boxed:end
    # A module with no functions is a valid program: the standalone branch
    # of Emitter.emit answers it with the no-op main (runtime init, return
    # 0), so `pass` and dead-store-only scripts compile like CPython runs
    # them (issue #2259).
    dwarf = _dwarf_emitter(module, debug_info)
    return Emitter(module, dwarf, wasm=wasm).emit(
        call, [] if args is None else args, standalone, library=library, binding=binding
    )
