# Issue #2493: an island-demoted function can name a class the native lane
# compiled. The island seed carries the class source, so constructing it in
# the demoted function answers like CPython instead of raising NameError.
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Plain:
    x: int
    name: str


def main() -> None:
    print(replace(Plain(1, "a"), x=2), eval("40 + 2"))


main()
