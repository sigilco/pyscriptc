"""list.clear empties the sequence in place: aliases keep watching the same
object drain. The old lowering rebound the name to a fresh empty list, so
aliases kept the old contents - `ys = xs; xs.clear()` printed len 3 for ys."""


def main() -> None:
    xs = [1, 2, 3]
    ys = xs
    xs.clear()
    print(len(xs), len(ys))

    ss = ["a", "bb", "ccc"]
    ts = ss
    ss.clear()
    print(len(ss), len(ts))

    fs = [1.5, 2.5]
    gs = fs
    fs.clear()
    print(len(fs), len(gs))

    rows = [[1], [2]]
    rs = rows
    rows.clear()
    print(len(rows), len(rs))

    ds = [{"k": 1}]
    es = ds
    ds.clear()
    print(len(ds), len(es))

    reuse = [1, 2, 3]
    reuse.clear()
    reuse.append(9)
    print(reuse)

    trailing = [1, 2, 3, 4]
    trailing.clear()
    trailing.extend([7, 8])
    print(trailing)


main()
