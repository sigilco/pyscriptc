"""str.isprintable over ASCII edges, separators, controls and non-ASCII letters."""


def run() -> None:
    cases: list[str] = ["", "abc", "a b", "a\x00b", " x", "x", "\x7f", "²", "€", " ", " ", "￿", "\U0001f600"]
    for ch in cases:
        print(ch.isprintable())
