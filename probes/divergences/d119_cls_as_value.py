class Model:
    def __init_subclass__(cls, tag: str = "") -> None:
        print(cls)
        print(cls == cls)


class User(Model, tag="u"):
    pass


class Post(Model, tag="p"):
    pass


def main() -> int:
    return 0


print(main())
