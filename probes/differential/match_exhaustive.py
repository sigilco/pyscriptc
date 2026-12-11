"""An exhaustive match - a wildcard last arm whose body always returns -
reads as exhaustive to the return-flow scan: the function compiles
without the trailing return a non-exhaustive match would need."""


def classify(n: int) -> str:
    match n:
        case 0:
            return "zero"
        case 1:
            return "one"
        case _:
            return "many"


def fallible(n: int) -> str:
    match n:
        case 0:
            return "zero"
        case 1:
            return "one"
    return "fell through"


print(classify(0), classify(1), classify(5))
print(fallible(0), fallible(1), fallible(7))
