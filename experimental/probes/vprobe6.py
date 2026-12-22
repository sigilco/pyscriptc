from psccontracts import requires, ensures

def absdone(x: int) -> int:
    requires(x > -9223372036854775808)
    if x < 0:
        r = 0 - x
    else:
        r = x
    ensures(r >= 0)
    return r
