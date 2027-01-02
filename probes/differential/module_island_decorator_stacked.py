"""A stacked Callable-annotated decoration chain at module scope (issue #2915).

The outer decorator of a stacked chain applied to an island-planned
definition escaped the demotion cascade: the accept pass excludes a def
whose decoration fences the signature pass from the ordinary function
list, so the island cascade never walked its decorator list, the outer
decorator stayed native-planned, and the island seed never defined it.
The chain failed inside the island with a NameError. The cascade now
walks every island-planned module def of the source tree, so the whole
chain rides the island and the seed defines it decorators-included.
"""

import functools
from collections.abc import Callable


def login_required(fn: Callable[[], None]) -> Callable[[], None]:
    @functools.wraps(fn)
    def wrapper() -> None:
        print("checked")
        fn()

    return wrapper


def audit(fn: Callable[[], None]) -> Callable[[], None]:
    @functools.wraps(fn)
    def wrapper() -> None:
        print("audit")
        fn()

    return wrapper


@audit
@login_required
def admin() -> None:
    print("admin")


def run() -> int:
    admin()
    return 0


run()
