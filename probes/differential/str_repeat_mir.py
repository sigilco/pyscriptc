def expand(base: str, count: int) -> str:
    return base * count


def expand_literal(count: int) -> str:
    return "xy" * count


def main() -> None:
    base: str = "aé"
    count: int = 3
    print(expand(base, count))
    print(len(expand(base, 0)))
    print(expand_literal(count - 1))
    print(len(expand("", count)))


main()
