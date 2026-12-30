# SPDX-License-Identifier: Apache-2.0
"""A container argument crosses a thread boundary with its exact static type."""

import threading


def work(xs: list[int]) -> None:
    total: int = 0
    for x in xs:
        total = total + x
    print("total", total)


def main() -> int:
    xs: list[int] = [1, 2, 3]
    t: threading.Thread = threading.Thread(target=work, args=(xs,))
    t.start()
    t.join()
    print("done")
    return 0


print(main())
