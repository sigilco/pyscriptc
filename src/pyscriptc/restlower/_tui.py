"""tui terminal lowering (issue #1865).

The immediate-mode terminal library lowers its POSIX seam to the runtime
intrinsics in `runtime/ps_tui.c`: raw mode, screen size and key reads. The
alternate screen, the line padding and the line-diff renderer are plain
stdout writes and stay Python-side. Key reads return small int keycodes:
printable ascii as itself; 1000 up, 1001 down, 1002 right, 1003 left;
1004 enter, 1005 esc, -1 eof.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._stdlib_shared import _mod_call
from pyscriptc.restlower._shared import _t_leaf

_SUBSET = ("enter_raw", "exit_raw", "width", "height", "read_key", "poll_key")
_INT_ROWS = ("width", "height", "read_key", "poll_key")


def _tui_call(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None, attr: str
) -> dict[str, Any]:
    if attr not in _SUBSET:
        lo.fail(node, "PS2001", f"tui.{attr} is not in the lowered subset of tui")
    lo._reject_keywords(node)
    if attr == "poll_key":
        if len(node.args) != 1:
            lo.fail(node, "PS2003", "tui.poll_key expects 1 argument(s)")
        ms = lo._expr(node.args[0])
        return _mod_call("tui", attr, [ms], _t_leaf("int"), span) | {"symbol": "ps_tui_poll_key"}
    if len(node.args) != 0:
        lo.fail(node, "PS2003", f"tui.{attr} expects 0 argument(s)")
    typ = _t_leaf("int") if attr in _INT_ROWS else _t_leaf("none")
    return _mod_call("tui", attr, [], typ, span) | {"symbol": "ps_tui_" + attr}
