"""_tui terminal lowering (issue #1865).

The seam is `_tui`, private by convention: the public `tui` package lives in
packaging/tui as real python importing this seam, so applications write
against library code and the intrinsics stay an implementation detail.

The immediate-mode terminal library lowers its POSIX seam to the runtime
intrinsics in `runtime/ps_tui.c`: raw mode, screen size, byte reads, the
cross-thread wake pipe and the alternate-screen fatal-repair marker. The
alternate-screen bytes, line padding and line-diff renderer stay Python-side.
The public package decodes the byte reads into streaming input events, so
terminal input policy is Python code rather than a tiny hard-coded C key
reader.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._stdlib_shared import _mod_call
from pyscriptc.restlower._shared import _t_leaf

_SUBSET = ("enter_raw", "exit_raw", "width", "height", "read_byte", "poll_byte", "wake", "enter_screen", "exit_screen")
_INT_ROWS = ("width", "height", "read_byte", "poll_byte")


def _tui_call(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None, attr: str
) -> dict[str, Any]:
    if attr not in _SUBSET:
        lo.fail(node, "PS2001", f"_tui.{attr} is not in the lowered subset of _tui")
    lo._reject_keywords(node)
    if attr == "poll_byte":
        if len(node.args) != 1:
            lo.fail(node, "PS2003", f"_tui.{attr} expects 1 argument(s)")
        ms = lo._expr(node.args[0])
        return _mod_call("_tui", attr, [ms], _t_leaf("int"), span) | {"symbol": "ps_tui_" + attr}
    if len(node.args) != 0:
        lo.fail(node, "PS2003", f"_tui.{attr} expects 0 argument(s)")
    typ = _t_leaf("int") if attr in _INT_ROWS else _t_leaf("none")
    return _mod_call("_tui", attr, [], typ, span) | {"symbol": "ps_tui_" + attr}
