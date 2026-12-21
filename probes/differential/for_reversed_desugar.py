"""`for x in reversed(xs)` over a list desugars to live reverse-index iteration:
no materialized copy, no iterator record, and the mutation semantics match
CPython's reverseiterator exactly (the eager-copy path they replace diverged
on shrink-during-iteration)."""


def main() -> None:
    acc = 0
    for x in reversed([1, 2, 3]):
        acc += x
    print(acc)

    out = []
    for x in reversed([1, 2, 3, 4, 5]):
        if x == 4:
            continue
        if x == 2:
            break
        out.append(x)
    print(out)

    xs = [1, 2, 3, 4]
    shifted = []
    for x in reversed(xs):
        shifted.append(x)
        if x == 4:
            xs.pop(0)
    print(shifted)

    xs2 = [1, 2, 3]
    cleared = []
    for x in reversed(xs2):
        cleared.append(x)
        xs2.clear()
    print(cleared)

    parts = "a,b,c".split(",")
    words = []
    for w in reversed(parts):
        words.append(w)
    print(words)

    total = 0
    for row in reversed([[1, 2], [3, 4], [5, 6]]):
        total += row[0]
    print(total)


main()
