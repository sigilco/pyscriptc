"""User exception class constructors as values (issue #1750).

A user exception class constructor in expression position builds the
same record the raise emission spells — the class instance rides as
the payload with its `__init__` already run — so the value re-raises
through the generalized reraise with identity intact, the custom
fields read back through the payload, a chained `super().__init__`
message is the record's message, and the value stores in containers,
iterates, and crosses factory boundaries exactly.
"""


class MyError(Exception):
    pass


class FieldError(Exception):
    def __init__(self, tag: str, code: int) -> None:
        self.tag = tag
        self.code = code
        super().__init__("fe:" + tag)


def make() -> MyError:
    return MyError("factory")


def main() -> int:
    e = MyError("boom")
    try:
        raise e
    except MyError as x:
        print("identity", x is e)
        print("str", str(x))
    f = FieldError("abc", 7)
    try:
        raise f
    except FieldError as y:
        print("fields", y.tag, y.code)
        print("chained", str(y))
    errors: list[Exception] = [e, f]
    print("container", len(errors))
    for err in errors:
        print("iter", type(err).__name__)
    g = make()
    try:
        raise g
    except MyError as z:
        print("factory", str(z))
    try:
        raise e
    except Exception as broad:
        print("broad", str(broad))
    return 0


main()
