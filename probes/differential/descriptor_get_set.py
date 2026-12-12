"""The instance-side descriptor protocol: __get__ and __set__ dispatch.

A class-body object whose type defines the hooks answers `obj.x` with the
`__get__` call and `obj.x = v` with the `__set__` call, CPython's data-
descriptor precedence over the instance home. The object is the one object
the class body created, so state the hooks write through the protocol is
visible across instances - the identity the class dictionary gives.
"""

from __future__ import annotations


class Field:
    def __init__(self) -> None:
        self.name: str = ""
        self.stored: str = "empty"

    def __set_name__(self, owner: object, name: str) -> None:
        self.name = name

    def __get__(self, obj: Model, objtype: object) -> str:
        return "got_" + self.name + "_" + self.stored

    def __set__(self, obj: Model, value: str) -> None:
        self.stored = value


class Model:
    id = Field()


class BaseField(Field):
    def __get__(self, obj: Base, objtype: object) -> str:
        return "got_" + self.name + "_" + self.stored

    def __set__(self, obj: Base, value: str) -> None:
        self.stored = value


class OptField:
    """The `Owner | None` spelling: the class-level read dispatches too."""

    def __init__(self) -> None:
        self.stored: str = "empty"

    def __get__(self, obj: OptModel | None, objtype: object) -> str:
        if obj is None:
            return "cls-" + self.stored
        return "inst-" + self.stored

    def __set__(self, obj: OptModel | None, value: str) -> None:
        self.stored = value


class OptModel:
    id = OptField()


class Base:
    code = BaseField()


class Sub(Base):
    pass


def main() -> None:
    m: Model = Model()
    print(m.id)
    m.id = "x"
    print(m.id)
    n: Model = Model()
    print(n.id)
    s: Sub = Sub()
    print(s.code)
    s.code = "w"
    print(s.code)


main()
