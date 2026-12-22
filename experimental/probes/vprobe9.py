def store_read(d: dict[int, int], k: int, v: int) -> int:
    d[k] = v
    r: int = d[k]
    assert r == v
    return r

def count_keys(d: dict[int, int], k: int) -> int:
    before: int = len(d)
    if k in d:
        d[k] = 99
        after: int = len(d)
        assert after == before
    else:
        d[k] = 99
        after2: int = len(d)
        assert after2 == before + 1
    return len(d)

def unguarded(d: dict[int, int], k: int) -> int:
    v: int = d[k]
    return v

def literal() -> int:
    d: dict[int, int] = {1: 2}
    r: int = d[1]
    assert r == 2
    return r
