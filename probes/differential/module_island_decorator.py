"""A Callable-annotated decorator applied at module scope (issue #2908).

The annotation island-routes the decoration chain: the decorator and the
decorated definition both plan island-side, so the module binding of the
decorated name must not emit a native closure cell - the seed owns the
definition, decorators included. Before the fix the native module init
built the closure for a symbol the native records had dropped and the
compile crashed with a raw KeyError in emit_closure; now the defHandle
trampoline path is never needed and the island executes the chain.
"""

import functools
from collections.abc import Callable


def audit(fn: Callable[[], None]) -> Callable[[], None]:
    @functools.wraps(fn)
    def wrapper() -> None:
        print("audit")
        fn()

    return wrapper


@audit
def admin() -> None:
    print("admin")


def run() -> int:
    admin()
    return 0


run()
