def check() -> None:
    big: int = 9007199254740993
    near: float = 9007199254740992.0
    print(big == near, big != near, big < near, big <= near, big > near, big >= near)
    print(near == big, near != big, near < big, near <= big, near > big, near >= big)
    small: int = 5
    half: float = 2.5
    print(small < half, small > half, small == half, half < small, half > small)
    nanv: float = float("nan")
    print(small == nanv, small != nanv, small < nanv, nanv < small)
    huge: float = 1e300
    print(small < huge, small > huge, huge > small, huge < small)
    negbig: int = -9007199254740993
    negnear: float = -9007199254740992.0
    print(negbig == negnear, negbig < negnear, negbig > negnear, negnear > negbig)


check()
