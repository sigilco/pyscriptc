CACHE = {}
ITEMS = []


def register(key: int, value: int) -> None:
    CACHE[key] = value


def main() -> None:
    for i in range(2000):
        register(i % 100, i)
        ITEMS.append(i % 7)
    total = 0
    for k in CACHE:
        total += CACHE[k]
    print(len(CACHE), total, len(ITEMS), sum(ITEMS))


main()
