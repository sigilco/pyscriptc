"""Constant-pool interning: repeated and distinct constants of every type.

Exercises the interning path - duplicate strings/ints/floats/bools must
behave exactly as literals regardless of pool slot reuse (issue #1922).
"""


def describe() -> str:
    parts: list[str] = []
    for word in ["alpha", "beta", "alpha", "gamma", "beta", "alpha"]:
        parts.append(word)
    total = 0
    for n in [7, 13, 7, 99, 13, 7, 1000]:
        total += n
    acc = 0.0
    for x in [1.5, 2.5, 1.5, -0.0, 0.0, 2.5]:
        acc += x
    flags = 0
    bools = [True, False, True, True, False]
    for i in range(len(bools)):
        if bools[i]:
            flags += 1
    return ",".join(parts) + "|" + str(total) + "|" + str(acc) + "|" + str(flags)


print(describe())
print(len(["k" + str(i) for i in range(40)]))
