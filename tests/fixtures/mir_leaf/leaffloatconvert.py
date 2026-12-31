def parse(s: str) -> float:
    return float(s)


def widen(n: int) -> float:
    return float(n)


def bit(b: bool) -> float:
    return float(b)


def ident(x: float) -> float:
    return float(x)


print(parse("12.3"), widen(-7), bit(True), ident(2.5))
