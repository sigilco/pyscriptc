# SPDX-License-Identifier: Apache-2.0
"""The smoke scenario: one input file, one argument, both streams and a non-zero exit."""

import sys


def count_words(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for word in text.split():
        counts[word] = counts.get(word, 0) + 1
    return counts


def main() -> None:
    path = sys.argv[1]
    with open(path, encoding="utf-8") as handle:
        counts = count_words(handle.read())
    words: list[str] = [word for word in counts]
    for word in sorted(words):
        print(f"{word}={counts[word]}")
    sys.stderr.write(f"{len(counts)} distinct words\n")
    sys.exit(3)


if __name__ == "__main__":
    main()
