"""__init_subclass__ fires once per subclass at class creation (issue #1709).

Covers: keyword forwarding with defaults filled, definition order across
sibling subclasses, the grandchild chain through an inherited hook, an
override in a middle class (the middle class's own creation fires the
parent's hook, its subclasses fire the override), and the registration
shape with the class id appended into a module-global list.
"""


class Model:
    def __init_subclass__(cls, table: str = "") -> None:
        print("model hook", table if table else "-")


class User(Model, table="users"):
    pass


class Order(Model):
    pass


class AdminUser(User, table="admins"):
    pass


registered: list[int] = []


class Registry:
    def __init_subclass__(cls) -> None:
        registered.append(cls)


class Alpha(Registry):
    pass


class Beta(Alpha):
    pass


class Middle(Model):
    def __init_subclass__(cls, table: str = "") -> None:
        print("middle hook", table if table else "-")


class Leaf(Middle, table="leaf"):
    pass


def run() -> int:
    print("registered", len(registered))
    return 0


run()
