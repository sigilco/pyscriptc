"""ExceptionGroup construction, str, and catching (issue #1750, slice 3).

The two-argument constructor lowers as a constructor value whose payload
is the sub-exception list; the runtime copies the list into the record so
a later mutation of the constructor's argument cannot reach in. The group
catches through the diamond MRO turn: `except Exception` and
`except BaseExceptionGroup` both match, matching CPython, while a pure
BaseExceptionGroup stays outside Exception. These spells byte-match
CPython, including the empty-list construction-time ValueError.
"""


def construct_and_str() -> int:
    errs: list[Exception] = [ValueError("a"), TypeError("b")]
    eg = ExceptionGroup("multi", errs)
    print(str(eg))
    one = ExceptionGroup("single", [KeyError("k")])
    print(str(one))
    return 0


def catch_shapes() -> int:
    errs: list[Exception] = [ValueError("a"), TypeError("b")]
    eg = ExceptionGroup("multi", errs)
    try:
        raise eg
    except ExceptionGroup as caught:
        print("by-name:", str(caught))
    try:
        raise eg
    except Exception as caught2:
        print("by-exception:", str(caught2))
    try:
        raise eg
    except BaseExceptionGroup as caught3:
        print("by-base-group:", str(caught3))
    try:
        raise ExceptionGroup("direct", [ValueError("x")])
    except Exception as caught4:
        print("direct:", str(caught4))
    return 0


def identity_through_reraise() -> int:
    errs: list[Exception] = [ValueError("a")]
    eg = ExceptionGroup("multi", errs)
    try:
        try:
            raise eg
        except Exception as inner:
            raise inner
    except Exception as outer:
        print("identity:", outer is eg)
    return 0


def nested_and_base() -> int:
    errs: list[Exception] = [ValueError("a"), TypeError("b")]
    eg = ExceptionGroup("multi", errs)
    nested = ExceptionGroup("outer", [eg])
    print(str(nested))
    beg = BaseExceptionGroup("base", [ValueError("v")])
    print(str(beg))
    return 0


def empty_is_a_value_error() -> int:
    empty: list[Exception] = []
    try:
        ExceptionGroup("empty", empty)
        print("no raise")
    except ValueError as e:
        print("VE:", str(e))
    return 0


def mutation_does_not_reach_in() -> int:
    errs: list[Exception] = [ValueError("a")]
    eg = ExceptionGroup("multi", errs)
    errs.append(TypeError("late"))
    print(str(eg))
    return 0


construct_and_str()
catch_shapes()
identity_through_reraise()
nested_and_base()
empty_is_a_value_error()
mutation_does_not_reach_in()


def exceptions_attribute() -> int:
    """`.exceptions` reads the group's items as a fresh list of the same
    records (a list, not CPython's tuple — mutation is the one divergence),
    and a non-group receiver raises AttributeError byte-exact."""
    errs: list[Exception] = [ValueError("a"), TypeError("b")]
    eg = ExceptionGroup("multi", errs)
    items = eg.exceptions
    print(len(items))
    print(items[0] is errs[0])
    for item in items:
        print(str(item))
    return 0


exceptions_attribute()
