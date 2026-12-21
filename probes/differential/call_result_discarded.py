def tag_row(row: list[int], tag: int) -> list[int]:
    row.append(tag)
    return row


def make_row(seed: int) -> list[int]:
    return [seed, seed + 1]


def split_words(text: str) -> list[str]:
    return text.split(",")


def main() -> None:
    acc = 0
    for rnd in range(300):
        row: list[int] = [rnd]
        tag_row(row, rnd)
        make_row(rnd)
        split_words("alpha,beta")
        acc += row[0] + len(row)
    print(acc)


main()
