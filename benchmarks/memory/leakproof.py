def work(n: int) -> int:
    total: int = 0
    i: int = 0
    while i < n:
        items: list[str] = []
        j: int = 0
        while j < 100:
            items.append("item-" + str(j) + "-" + str(i))
            j += 1
        s: str = ""
        for it in items:
            s = s + it
        total += len(s)
        i += 1
    return total


def main() -> None:
    print(work(100000))


main()
