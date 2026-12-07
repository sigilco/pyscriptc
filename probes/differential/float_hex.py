"""float.hex: the exact binary decomposition, zero signs, subnormals and the bare inf/nan."""


def run() -> None:
    print((3.5).hex())
    print((0.1).hex())
    print((0.0).hex())
    print((-0.0).hex())
    print((1e300).hex())
    print((1e-300).hex())
    print((5e-324).hex())
    print(float("inf").hex())
    print(float("nan").hex())
    print((-2.5).hex())
    y: float = 16.0
    print(y.hex())
