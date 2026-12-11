"""bytes.fromhex: the type-object staticmethod — pairs, whitespace skipping, empty and mixed case."""


def run() -> None:
    print(bytes.fromhex("ff00aa"))
    print(bytes.fromhex(""))
    print(bytes.fromhex("66 6f 6f"))
    print(bytes.fromhex("DEADbeef"))
    print(bytes.fromhex("66\t6f\n6f"))
    print(len(bytes.fromhex("de ad be ef")))
    b: bytes = bytes.fromhex("6869")
    print(b + bytes.fromhex("21"))
    d: dict[str, int] = dict.fromkeys(["a", "b"], 0)
    print(d["a"], len(d))
    print(dict.fromkeys(["x"], 7)["x"])
    seed: list[int] = []
    shared: dict[str, list[int]] = dict.fromkeys(["p", "q"], seed)
    shared["p"].append(1)
    print(shared["q"])
