"""int.bit_count, bit_length and is_integer, float.is_integer: the scalar numeric methods."""


def run() -> None:
    print((255).bit_count(), (255).bit_length())
    print((0).bit_count(), (0).bit_length())
    print((-5).bit_count(), (-5).bit_length())
    print((-9223372036854775807 - 1).bit_count(), (-9223372036854775807 - 1).bit_length())
    print((2**62 + 1).bit_count(), (2**62 + 1).bit_length())
    x: int = 42
    print(x.bit_count(), x.bit_length(), x.is_integer())
    print((3.0).is_integer(), (3.5).is_integer(), (-2.0).is_integer())
    print((0.1).is_integer(), (1e300).is_integer(), (0.0).is_integer())
    y: float = 7.5
    print(y.is_integer())
    print((7).as_integer_ratio(), (-3).as_integer_ratio(), (0).as_integer_ratio())
