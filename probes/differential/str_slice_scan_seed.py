# SPDX-License-Identifier: Apache-2.0
"""Large slice copies keep exact length and content behavior.

The mixed-width suffix walk is the consuming-loop shape whose copied backing
would otherwise need a fresh code-point scan before the next slice. The ASCII
walk covers the same seed path when byte length and code-point count agree.
"""


def consume(s: str, step: int, floor: int) -> int:
    total: int = 0
    rounds: int = 0
    while len(s) > floor:
        s = s[step:]
        rounds += 1
        total = (total + len(s) + ord(s[0]) * rounds) % 1000003
    return total + len(s)


def run() -> int:
    mixed: str = ("é" + "a" * 99) * 41
    ascii_text: str = "x" * 4096
    total: int = consume(mixed, 37, 100)
    total = (total * 3 + consume(ascii_text, 41, 120)) % 1000003

    u: str = "aé😀b€𐍈c" * 80
    mid: str = u[17:431]
    total = (total + len(mid) + ord(mid[0]) + ord(mid[-1])) % 1000003
    print(mid[:5], mid[-5:], len(mid), len(u[29:733]))
    return total


print(run())
