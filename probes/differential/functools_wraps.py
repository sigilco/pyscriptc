"""functools.wraps erases to the identity inside a user decorator.

Everything wraps copies - the name, the docstring, the module, the
`__wrapped__` link - is invisible in the subset (reading `fn.__name__`
fences PS2001), so the copy has no observable effect and the decoration
lowers the wrapper exactly as if the line were absent. The typed
decorator shape - the wrapper closure capturing the wrapped function -
applies at the definition: calling the decorated name runs the wrapper.
"""

import functools
from collections.abc import Callable
from functools import wraps


def login_required(fn: Callable[[], None]) -> Callable[[], None]:
    @functools.wraps(fn)
    def wrapper() -> None:
        print("checked")
        fn()

    return wrapper


def audit(fn: Callable[[], None]) -> Callable[[], None]:
    @wraps(fn)
    def wrapper() -> None:
        print("audit")
        fn()

    return wrapper


@login_required
def view() -> None:
    print("view")


@audit
@login_required
def admin() -> None:
    print("admin")


def run() -> int:
    view()
    admin()
    return 0


run()
