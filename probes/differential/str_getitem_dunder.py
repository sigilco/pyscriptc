# SPDX-License-Identifier: Apache-2.0
"""Direct string getitem calls follow subscript semantics in call order."""


def receiver() -> str:
    print("receiver")
    return "abcdef"


def start() -> int:
    print("start")
    return 1


def stop() -> int:
    print("stop")
    return 4


def none_bound() -> None:
    print("none")
    return None


def probe_main() -> None:
    print(repr(receiver().__getitem__(1)))
    print(repr(receiver().__getitem__(-1)))
    print(repr(receiver().__getitem__(slice(start(), stop()))))
    print(repr(receiver().__getitem__(slice(none_bound(), stop(), none_bound()))))
    print(repr(receiver().__getitem__(slice(4))))
    print(repr(receiver().__getitem__(slice(0, 5, 2))))


probe_main()
