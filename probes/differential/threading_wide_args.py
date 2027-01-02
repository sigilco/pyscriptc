# SPDX-License-Identifier: Apache-2.0
"""Thread arguments beyond the first three ride the closure env typed (issue #2751)."""

import threading


def work(a: int, b: str, c: float, d: bool, xs: list[int], e: int, f: int) -> None:
    total: int = a + e + f
    for x in xs:
        total = total + x
    print(b, c, d, total)


def main() -> int:
    t: threading.Thread = threading.Thread(target=work, args=(1, "mid", 2.5, True, [1, 2, 3], 10, 100))
    t.start()
    t.join()
    print("done")
    return 0


print(main())
