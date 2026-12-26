def raising() -> str:
    xs: list[int] = [0]
    try:
        xs = [1, 2]
        raise ValueError("x")
    except ValueError:
        pass
    return str(len(xs))


def plain() -> str:
    xs: list[int] = [0]
    try:
        raise ValueError("x")
    except ValueError:
        pass
    return str(len(xs))


def conditional(round: int) -> str:
    xs: list[int] = [0]
    try:
        if round == 1:
            xs = [1, 2, 3]
        else:
            xs = [4]
    except ValueError:
        pass
    return str(len(xs))


def borrowed() -> str:
    xs: list[int] = [0]
    ys: list[int] = [3, 4]
    try:
        xs = ys
    except ValueError:
        pass
    return str(len(xs))


def read_after_write() -> str:
    xs: list[int] = [0]
    try:
        xs = [1, 2]
        n = len(xs)
    except ValueError:
        n = 0
    return str(n) + ":" + str(len(xs))


print(raising())
print(plain())
print(conditional(1))
print(conditional(2))
print(borrowed())
print(read_after_write())
