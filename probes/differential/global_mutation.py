count: int = 0
name: str = "start"
ratio: float = 1.5


def bump() -> None:
    global count
    count = count + 1


def rename() -> None:
    global name
    name = "mutated"


def scale() -> None:
    global ratio
    ratio = ratio * 2.0


def read_all() -> str:
    return name + ":" + str(count)


bump()
bump()
rename()
scale()
print(count, name, ratio)
print(read_all())
# mutation visible across calls and after reads
bump()
print(count, read_all())
