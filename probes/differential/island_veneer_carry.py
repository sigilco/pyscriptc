"""The compat veneer carry into embedded CPython (issue #2754).

The lambda binding routes the module top level to the island; the seed
execs the original source, compat import included, and the carried facade
resolves it exactly the way the installed package would.
"""

from dataclasses import dataclass

from pyscriptc import dump, parse


@dataclass
class Item:
    x: int


print(parse(Item, '{"x": 1}').x)
print(dump(parse(Item, '{"x": 2}')))

f = lambda v: v + 1  # noqa: E731
print(f(2))
