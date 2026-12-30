# SPDX-License-Identifier: Apache-2.0
import operator


def probe_main() -> None:
    print(operator.truth(0), operator.truth(1), operator.truth(-2))
    print(operator.truth(0.0), operator.truth(0.5))
    print(operator.truth(""), operator.truth("x"))
    print(operator.truth(b""), operator.truth(b"x"))
    empty: list[int] = []
    full: list[int] = [0]
    print(operator.truth(empty), operator.truth(full))
    empty_d: dict[str, int] = {}
    full_d: dict[str, int] = {"a": 1}
    print(operator.truth(empty_d), operator.truth(full_d))


probe_main()
