"""dict(d) is the shallow copy constructor: the result mutates independently
of the source, keys and values are shared not cloned, and insertion order
follows the source."""


def main() -> None:
    d = {"a": 1, "b": 2}
    e = dict(d)
    e["c"] = 3
    e["a"] = 99
    print(len(d), len(e), d["a"], e["a"])
    print(sorted(e.keys()))

    sd = {"x": "alpha", "y": "beta"}
    se = dict(sd)
    se["z"] = "gamma"
    print(len(sd), len(se), se["x"])

    rows = {"r1": [1, 2], "r2": [3]}
    cop = dict(rows)
    cop["r3"] = [4]
    print(len(rows), len(cop), cop["r1"])
    cop["r1"].append(9)
    print(rows["r1"])

    n = 0
    for _i in range(50):
        tmp = dict(sd)
        n += len(tmp)
    print(n)


main()
