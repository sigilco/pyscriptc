"""str.isupper, islower and istitle over the case-property boundaries."""


def run() -> None:
    cases: list[str] = ["ABC", "abc", "Abc", "ABc", "ʰ", "Aʰ", "ʰx", "ǅ", "ǅx", "Aǅ", "ǅ ǅ", "Ⅰ", "xⅠ", "ⅠX", "ª", "aª"]
    for s in cases:
        print(s.isupper(), s.islower(), s.istitle())
