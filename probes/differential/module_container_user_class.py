# SPDX-License-Identifier: Apache-2.0
"""Module-level containers of user-class objects (issue #1754): the registry
shape web frameworks are built on. Elements keep identity across containers,
mutation through one read is visible in every other, and function bodies read
and write the containers through the process-wide slots.
"""


class Handler:
    def __init__(self, path: str) -> None:
        self.path = path
        self.hits = 0


ROUTES: list[Handler] = []
TABLE: dict[str, Handler] = {}


def register(path: str) -> None:
    h = Handler(path)
    ROUTES.append(h)
    TABLE[path] = h


def hit(path: str) -> None:
    if path in TABLE:
        TABLE[path].hits += 1


def main() -> int:
    register("/a")
    register("/b")
    hit("/a")
    hit("/a")
    total: int = 0
    for h in ROUTES:
        total += h.hits
    print("routes", len(ROUTES), ROUTES[0].path, total)
    print("table", TABLE["/b"].path, ROUTES[0] is TABLE["/a"])
    return 0


main()
