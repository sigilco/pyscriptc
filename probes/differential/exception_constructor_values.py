"""Exception constructors as values (issue #1750, slice 1).

A builtin exception constructor evaluates to the record the raise
machinery rides, so the value stores, crosses function boundaries,
sits in containers, and re-raises with its identity and message
intact. Multi-argument and non-scalar construction still fence.
"""


def make(tag: str) -> ValueError:
    return ValueError(tag)


def reraise(err: ValueError) -> str:
    try:
        raise err
    except ValueError as caught:
        return str(caught)


def main() -> int:
    e = ValueError("boom")
    print(str(e))
    print("[" + str(ValueError()) + "]")
    print(str(ValueError(42)))
    print(str(ValueError(True)))
    try:
        raise e
    except ValueError as caught:
        print("direct", str(caught))
    print("factory", reraise(make("made")))
    errors: list[ValueError] = [ValueError("one"), ValueError("two")]
    print(str(errors[0]), str(errors[1]))
    try:
        raise errors[1]
    except ValueError as caught:
        print("container", str(caught))
    # identity: the same record re-raised is the same object caught
    try:
        try:
            raise e
        except ValueError:
            raise
    except ValueError as outer:
        print("identity", outer is e)
    print(type(e).__name__)
    print(str(KeyError("k")))
    return 0


main()
